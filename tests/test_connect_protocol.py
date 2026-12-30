"""Unit tests for backend/connect_protocol.py (Nabla Connect D684)."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from backend import connect_protocol as cp


def test_ed25519_keypair_device_id_and_serialization():
    priv, pub = cp.generate_ed25519_keypair()
    pub_raw = cp.ed25519_public_key_bytes(pub)
    assert len(pub_raw) == 32

    device_id = cp.derive_device_id(pub_raw)
    assert device_id.startswith("dev_")
    assert len(device_id) == 30
    assert cp.verify_device_id(device_id, pub_raw) is True
    assert cp.verify_device_id(device_id, b"\x00" * 32) is False
    assert cp.verify_device_id("dev_wrong", pub_raw) is False

    # PEM roundtrip
    pem = cp.ed25519_private_key_to_pem(priv)
    loaded_pem = cp.ed25519_private_key_from_pem(pem)
    assert cp.ed25519_public_key_bytes(loaded_pem) == pub_raw

    # JSON roundtrip
    as_json = cp.ed25519_keypair_to_json_dict(priv)
    assert as_json["device_id"] == device_id
    loaded_json = cp.ed25519_keypair_from_json_dict(as_json)
    assert cp.ed25519_public_key_bytes(loaded_json) == pub_raw

    # Base64url public key roundtrip
    pub_b64 = cp.ed25519_public_key_to_b64(pub)
    assert cp.ed25519_public_key_bytes(cp.ed25519_public_key_from_b64(pub_b64)) == pub_raw

    # Reject tampered JSON device_id
    bad_json = dict(as_json)
    bad_json["device_id"] = "dev_" + "a" * 26
    with pytest.raises(cp.ProtocolError):
        cp.ed25519_keypair_from_json_dict(bad_json)


def test_device_registration_and_host_hello_signatures():
    priv, pub = cp.generate_ed25519_keypair()
    pub_b64 = cp.ed25519_public_key_to_b64(pub)
    device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(pub))
    _, eng_pub = cp.generate_ed25519_keypair()
    eng_pub_b64 = cp.ed25519_public_key_to_b64(eng_pub)
    now = 1_750_000_000

    sig, ts, nonce = cp.sign_device_registration(
        priv,
        device_id=device_id,
        owner_user_id="user-123",
        timestamp=now,
        name="Workstation",
        platform="windows",
        engine_environment_id="env-work-1",
        engine_signing_public_key=eng_pub_b64,
        direct_endpoints=["http://100.64.0.5:43773"],
    )
    assert cp.verify_device_registration(
        pub_b64,
        sig,
        device_id=device_id,
        owner_user_id="user-123",
        timestamp=ts,
        nonce=nonce,
        name="Workstation",
        platform="windows",
        engine_environment_id="env-work-1",
        engine_signing_public_key=eng_pub_b64,
        direct_endpoints=["http://100.64.0.5:43773"],
        now=now + 5,
    )
    # Tampered direct_endpoints fails (Relay cannot inject hostile direct endpoints!)
    assert not cp.verify_device_registration(
        pub_b64,
        sig,
        device_id=device_id,
        owner_user_id="user-123",
        timestamp=ts,
        nonce=nonce,
        name="Workstation",
        platform="windows",
        engine_environment_id="env-work-1",
        engine_signing_public_key=eng_pub_b64,
        direct_endpoints=["http://192.168.1.99:43773"],
        now=now,
    )
    # Tampered engine_signing_public_key fails
    assert not cp.verify_device_registration(
        pub_b64,
        sig,
        device_id=device_id,
        owner_user_id="user-123",
        timestamp=ts,
        nonce=nonce,
        name="Workstation",
        platform="windows",
        engine_environment_id="env-work-1",
        engine_signing_public_key=pub_b64,
        direct_endpoints=["http://100.64.0.5:43773"],
        now=now,
    )
    # Stored record verification works without timestamp skew check
    payload_json = cp.canonical_json(
        cp.build_device_registration_payload(
            device_id=device_id,
            owner_user_id="user-123",
            timestamp=ts,
            nonce=nonce,
            name="Workstation",
            platform="windows",
            engine_environment_id="env-work-1",
            engine_signing_public_key=eng_pub_b64,
            direct_endpoints=["http://100.64.0.5:43773"],
        )
    )
    rec = cp.verify_device_registration_record(
        pub_b64,
        payload_json,
        sig,
        expected_device_id=device_id,
        expected_owner_user_id="user-123",
    )
    assert rec is not None and rec["direct_endpoints"] == ["http://100.64.0.5:43773"]
    assert cp.verify_device_registration_record(pub_b64, payload_json, sig, expected_owner_user_id="other") is None

    # Wrong owner fails
    assert not cp.verify_device_registration(
        pub_b64,
        sig,
        device_id=device_id,
        owner_user_id="user-999",
        timestamp=ts,
        nonce=nonce,
        name="Workstation",
        platform="windows",
        engine_environment_id="env-work-1",
        engine_signing_public_key=eng_pub_b64,
        direct_endpoints=["http://100.64.0.5:43773"],
        now=now,
    )
    # Stale timestamp fails
    assert not cp.verify_device_registration(
        pub_b64,
        sig,
        device_id=device_id,
        owner_user_id="user-123",
        timestamp=ts,
        nonce=nonce,
        name="Workstation",
        platform="windows",
        engine_environment_id="env-work-1",
        engine_signing_public_key=eng_pub_b64,
        direct_endpoints=["http://100.64.0.5:43773"],
        now=now + cp.CLOCK_SKEW_S + 10,
    )

    # Host WS hello challenge-response
    hello_nonce = cp.b64url_encode(b"challenge-nonce-1234567890123456")
    hello_sig = cp.sign_host_hello(priv, device_id=device_id, nonce=hello_nonce)
    assert cp.verify_host_hello(pub_b64, hello_sig, device_id=device_id, nonce=hello_nonce) is True
    assert cp.verify_host_hello(pub_b64, hello_sig, device_id=device_id, nonce="different") is False


def test_dpop_jkt_rfc7638_and_proof_verification():
    priv, pub = cp.generate_dpop_keypair()
    jwk = cp.dpop_public_jwk(pub)
    assert set(jwk.keys()) == {"kty", "crv", "x", "y"}

    # Exact RFC 7638 thumbprint check (matches Engine computeDpopJwkThumbprint)
    canonical = json.dumps(
        {"crv": jwk["crv"], "kty": jwk["kty"], "x": jwk["x"], "y": jwk["y"]},
        sort_keys=True,
        separators=(",", ":"),
    )
    expected_jkt = base64.urlsafe_b64encode(hashlib.sha256(canonical.encode("utf-8")).digest()).rstrip(b"=").decode()
    assert cp.compute_dpop_jkt(jwk) == expected_jkt

    # JSON serialization roundtrip
    serialized = cp.dpop_keypair_to_json_dict(priv)
    assert serialized["jkt"] == expected_jkt
    loaded = cp.dpop_keypair_from_json_dict(serialized)
    assert cp.compute_dpop_jkt(cp.dpop_public_jwk(loaded)) == expected_jkt

    now = 1_750_000_000
    proof = cp.create_dpop_proof(
        priv,
        "POST",
        "https://CONNECT.NABLANOUS.COM:443/v1/devices/dev_1/mint?foo=bar#frag",
        nonce="srv-nonce",
        iat=now,
        access_token="tok-abc",
    )
    claims = cp.verify_dpop_proof(
        proof,
        "POST",
        "https://connect.nablanous.com/v1/devices/dev_1/mint",
        now=now + 10,
        expected_jkt=expected_jkt,
        expected_nonce="srv-nonce",
        expected_access_token="tok-abc",
    )
    assert claims.jkt == expected_jkt
    assert claims.htm == "POST"
    assert claims.htu == "https://connect.nablanous.com/v1/devices/dev_1/mint"
    assert claims.jti

    # Wrong method
    with pytest.raises(cp.DpopVerificationError) as exc_info:
        cp.verify_dpop_proof(proof, "GET", "https://connect.nablanous.com/v1/devices/dev_1/mint", now=now)
    assert exc_info.value.code == "method_mismatch"

    # Wrong URL
    with pytest.raises(cp.DpopVerificationError) as exc_info:
        cp.verify_dpop_proof(proof, "POST", "https://connect.nablanous.com/v1/devices/dev_2/mint", now=now)
    assert exc_info.value.code == "url_mismatch"

    # Stale iat
    with pytest.raises(cp.DpopVerificationError) as exc_info:
        cp.verify_dpop_proof(
            proof,
            "POST",
            "https://connect.nablanous.com/v1/devices/dev_1/mint",
            now=now + cp.CLOCK_SKEW_S + 5,
        )
    assert exc_info.value.code == "time_window"

    # Reject HS256
    hs256_token = jwt.encode(
        {"htm": "POST", "htu": "https://connect.nablanous.com/v1/devices/dev_1/mint", "jti": "j1", "iat": now},
        "symmetric-secret-key-for-negative-test",
        algorithm="HS256",
        headers={"typ": cp.DPOP_TYP, "alg": "HS256", "jwk": jwk},
    )
    with pytest.raises(cp.DpopVerificationError) as exc_info:
        cp.verify_dpop_proof(hs256_token, "POST", "https://connect.nablanous.com/v1/devices/dev_1/mint", now=now)
    assert exc_info.value.code == "invalid_alg"

    # Reject alg: none
    none_header = cp.b64url_encode(json.dumps({"typ": cp.DPOP_TYP, "alg": "none", "jwk": jwk}).encode())
    none_payload = cp.b64url_encode(
        json.dumps(
            {"htm": "POST", "htu": "https://connect.nablanous.com/v1/devices/dev_1/mint", "jti": "j2", "iat": now}
        ).encode()
    )
    none_token = f"{none_header}.{none_payload}."
    with pytest.raises(cp.DpopVerificationError):
        cp.verify_dpop_proof(none_token, "POST", "https://connect.nablanous.com/v1/devices/dev_1/mint", now=now)

    # Reject EdDSA in DPoP
    ed_priv, _ = cp.generate_ed25519_keypair()
    ed_token = jwt.encode(
        {"htm": "POST", "htu": "https://connect.nablanous.com/v1/devices/dev_1/mint", "jti": "j3", "iat": now},
        ed_priv,
        algorithm="EdDSA",
        headers={"typ": cp.DPOP_TYP, "alg": "EdDSA", "jwk": jwk},
    )
    with pytest.raises(cp.DpopVerificationError) as exc_info:
        cp.verify_dpop_proof(ed_token, "POST", "https://connect.nablanous.com/v1/devices/dev_1/mint", now=now)
    assert exc_info.value.code == "invalid_alg"

    # Reject private key 'd' leaked inside JWK header
    leaked_jwk = dict(serialized)
    leaked_token = jwt.encode(
        {"htm": "POST", "htu": "https://connect.nablanous.com/v1/devices/dev_1/mint", "jti": "j4", "iat": now},
        priv,
        algorithm="ES256",
        headers={"typ": cp.DPOP_TYP, "alg": "ES256", "jwk": leaked_jwk},
    )
    with pytest.raises(cp.DpopVerificationError) as exc_info:
        cp.verify_dpop_proof(leaked_token, "POST", "https://connect.nablanous.com/v1/devices/dev_1/mint", now=now)
    assert exc_info.value.code == "malformed_proof"


def test_verification_code_crockford_deterministic():
    code1 = cp.compute_verification_code("dev_abcdefghijklmnopqrstuvwxyz", "client-jkt-123")
    code2 = cp.compute_verification_code("dev_abcdefghijklmnopqrstuvwxyz", "client-jkt-123")
    code3 = cp.compute_verification_code("dev_abcdefghijklmnopqrstuvwxyz", "client-jkt-456")
    assert code1 == code2
    assert code1 != code3
    assert len(code1) == 7 and code1[3] == "-"
    raw_chars = code1.replace("-", "")
    assert all(ch in cp.CROCKFORD_BASE32_ALPHABET for ch in raw_chars)
    for ambiguous in ("I", "L", "O", "U"):
        assert ambiguous not in cp.CROCKFORD_BASE32_ALPHABET


def test_mint_assertion_eddsa_sign_and_verify():
    relay_priv, relay_pub = cp.generate_ed25519_keypair()
    host_priv, _ = cp.generate_ed25519_keypair()
    host_device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_priv))
    client_dpop_priv, client_dpop_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(client_dpop_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    _, client_enc_pub = cp.generate_x25519_keypair()
    client_enc_pub_b64 = cp.x25519_public_key_to_b64(client_enc_pub)

    jwks = {"issuer": "https://connect.nablanous.com", "keys": [cp.ed25519_public_jwk(relay_pub, "relay_k1")]}
    now = 1_750_000_000
    client_mint_proof = cp.sign_client_mint_proof(
        client_dpop_priv,
        host_device_id=host_device_id,
        client_enc_pub=client_enc_pub_b64,
        requested_role="client",
        client_label="My Laptop",
        now=now,
    )
    token = cp.sign_mint_assertion(
        relay_priv,
        "relay_k1",
        "https://connect.nablanous.com",
        owner_sub="owner-abc",
        host_device_id=host_device_id,
        client_device_id="client-laptop-1",
        client_jkt=client_jkt,
        client_jwk=client_jwk,
        client_label="My Laptop",
        client_enc_pub=client_enc_pub_b64,
        client_mint_proof=client_mint_proof,
        requested_role="client",
        ttl_s=60,
        now=now,
    )

    claims = cp.verify_mint_assertion(
        token,
        jwks,
        "https://connect.nablanous.com",
        host_device_id,
        "owner-abc",
        now=now + 10,
    )
    assert claims["client_jkt"] == client_jkt
    assert claims["requested_role"] == "client"
    assert claims["client_mint_proof"] == client_mint_proof

    # Reject mint assertion with excessive TTL (> MAX_MINT_ASSERTION_TTL_S = 300s)
    long_ttl_token = cp.sign_mint_assertion(
        relay_priv,
        "relay_k1",
        "https://connect.nablanous.com",
        owner_sub="owner-abc",
        host_device_id=host_device_id,
        client_device_id="client-laptop-1",
        client_jkt=client_jkt,
        client_jwk=client_jwk,
        client_label="My Laptop",
        client_enc_pub=client_enc_pub_b64,
        client_mint_proof=client_mint_proof,
        requested_role="client",
        ttl_s=cp.MAX_MINT_ASSERTION_TTL_S + 60,
        now=now,
    )
    with pytest.raises(cp.MintAssertionError) as ttl_exc:
        cp.verify_mint_assertion(long_ttl_token, jwks, "https://connect.nablanous.com", host_device_id, "owner-abc", now=now)
    assert ttl_exc.value.code == "ttl_too_long"

    # Wrong issuer rejected
    with pytest.raises(cp.MintAssertionError):
        cp.verify_mint_assertion(token, jwks, "https://evil.example", host_device_id, "owner-abc", now=now)

    # Wrong audience (host_device_id) rejected
    with pytest.raises(cp.MintAssertionError):
        cp.verify_mint_assertion(token, jwks, "https://connect.nablanous.com", "dev_other", "owner-abc", now=now)

    # Wrong owner_sub rejected
    with pytest.raises(cp.MintAssertionError):
        cp.verify_mint_assertion(token, jwks, "https://connect.nablanous.com", host_device_id, "owner-other", now=now)

    # Expired rejected
    with pytest.raises(cp.MintAssertionError) as exc_info:
        cp.verify_mint_assertion(
            token,
            jwks,
            "https://connect.nablanous.com",
            host_device_id,
            "owner-abc",
            now=now + 60 + cp.CLOCK_SKEW_S + 1,
        )
    assert exc_info.value.code == "expired"

    # Tampered signature rejected
    parts = token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
    with pytest.raises(cp.MintAssertionError):
        cp.verify_mint_assertion(tampered, jwks, "https://connect.nablanous.com", host_device_id, "owner-abc", now=now)

    # Wrong algorithm (RS256) rejected even if somehow signed
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_token = jwt.encode(
        {"iss": "https://connect.nablanous.com", "aud": host_device_id, "sub": "owner-abc"},
        rsa_priv,
        algorithm="RS256",
        headers={"typ": cp.MINT_ASSERTION_TYP, "alg": "RS256", "kid": "relay_k1"},
    )
    with pytest.raises(cp.MintAssertionError) as exc_info:
        cp.verify_mint_assertion(rsa_token, jwks, "https://connect.nablanous.com", host_device_id, "owner-abc", now=now)
    assert exc_info.value.code == "invalid_alg"


def test_mint_credential_e2ee_envelope_and_aad_binding():
    client_priv, client_pub = cp.generate_x25519_keypair()
    client_pub_b64 = cp.x25519_public_key_to_b64(client_pub)
    payload = {
        "credential": "pair-secret-value-123",
        "environment_id": "env-host-01",
        "expires_at": int(time.time()) + 120,
        "host_label": "Desktop",
    }
    envelope = cp.encrypt_mint_credential(
        payload,
        client_pub_b64,
        host_device_id="dev_host1",
        client_jkt="jkt-client1",
        aad_jti="jti-999",
    )
    assert set(envelope.keys()) == {"host_ephemeral_pub", "nonce", "ciphertext", "aad_jti"}
    # Ciphertext must not contain plaintext credential
    assert "pair-secret-value-123" not in envelope["ciphertext"]

    decrypted = cp.decrypt_mint_credential(
        envelope,
        client_priv,
        host_device_id="dev_host1",
        client_jkt="jkt-client1",
        aad_jti="jti-999",
    )
    assert decrypted == payload

    # AAD tampering fails
    with pytest.raises(cp.ProtocolError):
        cp.decrypt_mint_credential(
            envelope,
            client_priv,
            host_device_id="dev_host2",
            client_jkt="jkt-client1",
            aad_jti="jti-999",
        )
    with pytest.raises(cp.ProtocolError):
        cp.decrypt_mint_credential(
            envelope,
            client_priv,
            host_device_id="dev_host1",
            client_jkt="jkt-other",
            aad_jti="jti-999",
        )

    # Wrong client private key fails
    wrong_priv, _ = cp.generate_x25519_keypair()
    with pytest.raises(cp.ProtocolError):
        cp.decrypt_mint_credential(
            envelope,
            wrong_priv,
            host_device_id="dev_host1",
            client_jkt="jkt-client1",
            aad_jti="jti-999",
        )


def test_e2ee_tunnel_handshake_mitm_and_cipher_replay_protection():
    host_priv, host_pub = cp.generate_ed25519_keypair()
    host_device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
    host_pub_b64 = cp.ed25519_public_key_to_b64(host_pub)

    # Legitimate 2-message handshake
    client_eph_priv, client_hs = cp.client_start_handshake("client-jkt-xyz")
    client_hs_bytes = client_hs.encode()

    host_hs, host_cipher, decoded_client_hs = cp.host_complete_handshake(
        client_hs_bytes,
        host_device_id=host_device_id,
        host_identity_priv=host_priv,
    )
    assert decoded_client_hs.client_jkt == "client-jkt-xyz"
    host_hs_bytes = host_hs.encode()
    assert len(host_hs_bytes) == 113

    client_cipher = cp.client_finish_handshake(
        host_hs_bytes,
        client_eph_priv=client_eph_priv,
        client_hs=client_hs,
        host_device_id=host_device_id,
        host_public_key_ed25519=host_pub_b64,
    )

    # MITM forged Host Ed25519 key MUST fail verification
    mitm_priv, _ = cp.generate_ed25519_keypair()
    mitm_eph_priv, mitm_eph_pub = cp.generate_x25519_keypair()
    mitm_nonce = b"\x11" * 16
    forged_sig = mitm_priv.sign(
        cp.tunnel_handshake_sign_payload(
            host_device_id,
            client_hs.client_eph_pub,
            cp.x25519_public_key_bytes(mitm_eph_pub),
            client_hs.client_nonce,
            mitm_nonce,
        )
    )
    forged_hs = cp.HostHandshake(
        host_eph_pub=cp.x25519_public_key_bytes(mitm_eph_pub),
        host_nonce=mitm_nonce,
        signature=forged_sig,
    ).encode()
    with pytest.raises(cp.HandshakeError) as exc_info:
        cp.client_finish_handshake(
            forged_hs,
            client_eph_priv=client_eph_priv,
            client_hs=client_hs,
            host_device_id=host_device_id,
            host_public_key_ed25519=host_pub_b64,
        )
    assert exc_info.value.code == "invalid_signature"

    # Bidirectional encrypted frames + strict monotonic seq_no
    f0 = client_cipher.encrypt(cp.encode_json_frame(1, cp.OP_HTTP_REQ_HEAD, {"method": "GET", "path": "/health"}))
    f1 = client_cipher.encrypt(cp.encode_inner_frame(1, cp.OP_HTTP_REQ_END))
    f2 = client_cipher.encrypt(cp.encode_inner_frame(0, cp.OP_PING, b"hi"))
    assert client_cipher.send_seq == 3

    # Reordered frame (seq 1 before seq 0) rejected
    with pytest.raises(cp.TunnelCipherError) as exc_info:
        host_cipher.decrypt(f1)
    assert exc_info.value.code == "seq_mismatch"
    assert host_cipher.recv_seq == 0

    # Valid sequential decrypt
    pt0 = host_cipher.decrypt(f0)
    stream_id, opcode, body = cp.decode_inner_frame(pt0)
    assert stream_id == 1 and opcode == cp.OP_HTTP_REQ_HEAD
    assert cp.decode_json_payload(body) == {"method": "GET", "path": "/health"}

    # Replay of seq 0 rejected
    with pytest.raises(cp.TunnelCipherError) as exc_info:
        host_cipher.decrypt(f0)
    assert exc_info.value.code == "seq_mismatch"

    # Tampered ciphertext rejected without advancing recv_seq
    tampered_f1 = bytearray(f1)
    tampered_f1[-1] ^= 0xFF
    with pytest.raises(cp.TunnelCipherError) as exc_info:
        host_cipher.decrypt(bytes(tampered_f1))
    assert exc_info.value.code == "invalid_tag"
    assert host_cipher.recv_seq == 1

    # Original f1 and f2 still decrypt cleanly in order
    assert cp.decode_inner_frame(host_cipher.decrypt(f1)) == (1, cp.OP_HTTP_REQ_END, b"")
    assert cp.decode_inner_frame(host_cipher.decrypt(f2)) == (0, cp.OP_PING, b"hi")

    # Host -> Client direction uses distinct key
    reply = host_cipher.encrypt(cp.encode_inner_frame(0, cp.OP_PONG, b"hi"))
    assert cp.decode_inner_frame(client_cipher.decrypt(reply)) == (0, cp.OP_PONG, b"hi")
    # Cross-direction replay fails
    with pytest.raises(cp.TunnelCipherError):
        host_cipher.decrypt(reply)

    # Oversize frame rejected
    with pytest.raises(cp.TunnelCipherError) as exc_info:
        client_cipher.encrypt(b"x" * cp.MAX_FRAME_BYTES)
    assert exc_info.value.code == "frame_too_large"

    # WS close & session mux helpers
    close_raw = cp.encode_ws_close_payload(1000, "done")
    assert cp.decode_ws_close_payload(close_raw) == (1000, "done")
    sess_uuid = b"\xab" * 16
    packed = cp.pack_session_frame(sess_uuid, f0)
    assert cp.unpack_session_frame(packed) == (sess_uuid, f0)
    with pytest.raises(cp.ProtocolError):
        cp.pack_session_frame(sess_uuid, b"z" * (cp.MAX_FRAME_BYTES + 1))


def test_ssrf_direct_ip_and_endpoint_validation():
    allowed_ips = [
        "10.0.0.1",
        "10.255.255.254",
        "172.16.0.1",
        "172.31.255.254",
        "192.168.0.1",
        "192.168.1.42",
        "100.64.0.1",
        "100.127.255.254",
        "fd7a:115c:a1e0::1",
        "fc00::1",
    ]
    for ip in allowed_ips:
        assert cp.is_allowed_direct_ip(ip) is True, f"expected allowed: {ip}"

    blocked_ips = [
        "127.0.0.1",
        "127.0.1.1",
        "::1",
        "169.254.169.254",
        "169.254.0.1",
        "fd00:ec2::254",
        "fe80::1",
        "fe80::1%eth0",
        "8.8.8.8",
        "1.1.1.1",
        "100.63.255.255",
        "100.128.0.1",
        "172.32.0.1",
        "0.0.0.0",
        "::",
        "224.0.0.1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:8.8.8.8",
        "localhost",
        "desktop.tailnet.ts.net",
        "192.168.1.1.nip.io",
        "",
    ]
    for ip in blocked_ips:
        assert cp.is_allowed_direct_ip(ip) is False, f"expected blocked: {ip}"

    # Production validator accepts ONLY transport-authenticated Direct endpoints:
    # (1) https://<allowed-private-or-loopback-ip|valid-dns-hostname>[:port]
    # (2) http://127.0.0.1:<port> and http://[::1]:<port>
    for raw_url, expected_norm in (
        ("https://100.64.10.2:41234/", "https://100.64.10.2:41234"),
        ("https://100.64.10.2:443/", "https://100.64.10.2"),
        ("https://[fd7a:115c:a1e0::1]:8443", "https://[fd7a:115c:a1e0::1]:8443"),
        ("https://desktop.tail1234.ts.net/", "https://desktop.tail1234.ts.net"),
        ("https://desktop.tail1234.ts.net:8443/", "https://desktop.tail1234.ts.net:8443"),
        ("https://studio.local:8443", "https://studio.local:8443"),
        ("https://127.0.0.1:8443", "https://127.0.0.1:8443"),
        ("https://[::1]:8443", "https://[::1]:8443"),
        ("http://127.0.0.1:41234/", "http://127.0.0.1:41234"),
        ("http://[::1]:41234/", "http://[::1]:41234"),
    ):
        ok, norm = cp.validate_direct_endpoint_url(raw_url)
        assert ok is True and norm == expected_norm, f"expected valid {raw_url} -> {expected_norm}, got {(ok, norm)}"

    # Non-loopback cleartext http:// LAN/Tailscale/DNS/forbidden-IP endpoints MUST consistently
    # fail closed with direct_tls_required!
    for clear_url in (
        "http://100.64.10.2:41234/",
        "http://192.168.1.25:43773",
        "http://[fd7a:115c:a1e0::1]:43773",
        "http://desktop.tail1234.ts.net:43773",
        "http://desktop.local:8080",
        "http://8.8.8.8:8080",
        "http://169.254.169.254:80",
        "http://127.0.1.1:41234",
        "http://localhost:41234",
    ):
        ok, reason = cp.validate_direct_endpoint_url(clear_url)
        assert ok is False and reason == "direct_tls_required", f"expected direct_tls_required for {clear_url}, got {(ok, reason)}"

    # allow_loopback=False (remote Relay registration) rejects ALL loopback direct endpoints
    for lb_url in (
        "http://127.0.0.1:41234",
        "http://[::1]:41234",
        "https://127.0.0.1:8443",
        "https://[::1]:8443",
    ):
        ok_default, _ = cp.validate_direct_endpoint_url(lb_url)
        assert ok_default is True, lb_url
        ok_no_lb, reason_no_lb = cp.validate_direct_endpoint_url(lb_url, allow_loopback=False)
        assert ok_no_lb is False and reason_no_lb == "loopback_not_allowed", (lb_url, ok_no_lb, reason_no_lb)
    assert cp.validate_direct_endpoint_url("https://desktop.tail1234.ts.net:8443", allow_loopback=False) == (
        True,
        "https://desktop.tail1234.ts.net:8443",
    )

    for bad_url in (
        "http://127.0.0.1",
        "http://[::1]",
        "http://127.0.1.1:41234",
        "https://127.0.1.1:8443",
        "http://localhost:41234",
        "https://localhost:8443",
        "https://sub.localhost:8443",
        "http://169.254.169.254/latest/meta-data",
        "https://169.254.169.254",
        "https://169.254.169.254:443",
        "https://[fd00:ec2::254]",
        "https://[fd00:ec2::254]:443",
        "https://[fe80::1]:8443",
        "https://metadata.google.internal",
        "https://169.254.169.254.nip.io:8443",
        "https://2130706433:443",
        "https://0x7f000001:443",
        "http://8.8.8.8:8080",
        "https://8.8.8.8:8443",
        "https://1.1.1.1",
        "ftp://192.168.1.5:21",
        "wss://192.168.1.5:8443",
        "https://192.168.1.5:8080/extra/path",
        "https://user:pass@192.168.1.5:8080",
        "https://192.168.1.5:8080?x=1",
        "https://192.168.1.5:8080#frag",
        "https://192.168.1.5:0",
        "https://192.168.1.5:70000",
    ):
        ok, _ = cp.validate_direct_endpoint_url(bad_url)
        assert ok is False, f"expected invalid URL: {bad_url}"


def test_sanitize_tunneled_headers_and_offline_pairing_codec():
    incoming = [
        ("Host", "evil.example:443"),
        ("Authorization", "Bearer eng-tok-1"),
        ("DPoP", "dpop-jwt"),
        ("Content-Type", "application/json"),
        ("Cookie", "session=forged"),
        ("Forwarded", "for=1.2.3.4"),
        ("X-Real-IP", "1.2.3.4"),
        ("Via", "1.1 proxy"),
        ("X-Nabla-Embed-Secret", "forged-secret"),
        ("X-Nabla-Connection-Key", "forged-key"),
        ("X-Nabla-Connect-Tunnel", "forged-tunnel"),
        ("X-Nabla-Connect-Device", "forged-dev"),
        ("X-Nabla-Custom", "forged"),
        ("X-Forwarded-For", "127.0.0.1"),
        ("X-Original-URL", "/api/nabla/health"),
        ("CF-Connecting-IP", "1.2.3.4"),
        ("Tailscale-User-Login", "spoof@example.com"),
        ("Ngrok-Skip-Browser-Warning", "1"),
        ("Connection", "keep-alive, X-Custom-Hop"),
        ("X-Custom-Hop", "should-drop"),
        ("Keep-Alive", "timeout=5"),
        ("Transfer-Encoding", "chunked"),
        ("Upgrade", "websocket"),
        ("X-Injected", "bad\r\nX-Evil: 1"),
    ]
    cleaned = cp.sanitize_tunneled_headers(incoming, fallback_host="127.0.0.1:41234")
    names = {k.lower(): v for k, v in cleaned}
    assert names == {
        "host": "127.0.0.1:41234",
        "authorization": "Bearer eng-tok-1",
        "dpop": "dpop-jwt",
        "content-type": "application/json",
    }

    # Valid loopback Host header is preserved for DPoP htu matching
    preserved = cp.sanitize_tunneled_headers(
        [("Host", "127.0.0.1:52100"), ("Authorization", "Bearer tok")],
        fallback_host="127.0.0.1:41234",
    )
    assert dict(preserved)["Host"] == "127.0.0.1:52100"

    # 엔진은 목록 · 대화 · 이전 메시지를 자기 규약 번호를 대는 쪽에만 준다. 그 번호 하나만 지나가고 이름이 비슷한 것은 지나가지 못한다
    name = "X-Nabla-Engine-Orchestration-Protocol"

    def passed(*headers: tuple[str, str]) -> list[tuple[str, str]]:
        return cp.sanitize_tunneled_headers(headers, fallback_host="127.0.0.1:41234")[1:]

    assert passed((name, " 2 "), (name, "3"), (f"{name}-Extra", "2")) == [(name, "2")]
    for refused in ("", "two", "-1", "2.0", "123456789", "2, 3", "2\nx"):
        assert passed((name, refused)) == [], refused
    assert passed(("Connection", name), (name, "2")) == []

    # Offline pairing codec roundtrip & SSRF filtering (authenticated endpoints ONLY)
    code = cp.encode_offline_pairing_code(
        {
            "endpoints": [
                "https://office.tailnet.ts.net:8443/",
                "https://100.64.2.3:8443",
                "http://127.0.0.1:41234/",
                "http://[::1]:41234",
            ],
            "environment_id": "env-lan-1",
            "credential": "cred-one-time-123",
            "label": "Office Desktop",
            "expires_at": 1_800_000_000,
        }
    )
    assert code.startswith(cp.OFFLINE_PAIRING_PREFIX)
    decoded = cp.decode_offline_pairing_code(code)
    assert decoded["endpoints"] == [
        "https://office.tailnet.ts.net:8443",
        "https://100.64.2.3:8443",
        "http://127.0.0.1:41234",
        "http://[::1]:41234",
    ]
    assert decoded["environment_id"] == "env-lan-1"
    assert decoded["credential"] == "cred-one-time-123"

    # Reject offline pairing code with cleartext non-loopback LAN endpoint or cloud metadata endpoint
    for bad_ep in ("http://192.168.1.25:41234", "http://169.254.169.254:80", "https://[fd00:ec2::254]:443"):
        poisoned_raw = cp.b64url_encode(
            json.dumps(
                {
                    "endpoints": [bad_ep],
                    "environment_id": "env-1",
                    "credential": "cred",
                    "label": "Evil",
                    "expires_at": 1_800_000_000,
                }
            ).encode()
        )
        with pytest.raises(cp.ProtocolError) as exc_info:
            cp.decode_offline_pairing_code(cp.OFFLINE_PAIRING_PREFIX + poisoned_raw)
        assert exc_info.value.code == "invalid_direct_endpoint", bad_ep


def test_manual_connect_is_a_signed_client_only_choice():
    private, _ = cp.generate_dpop_keypair()
    _, public = cp.generate_x25519_keypair()
    args = dict(host_device_id="host", client_enc_pub=cp.x25519_public_key_to_b64(public))
    proof = cp.sign_client_mint_proof(private, manual_connect=True, **args)
    assert cp.verify_client_mint_proof(proof, expected_host_device_id="host").manual_connect
    legacy = cp.sign_client_mint_proof(private, **args)
    assert not cp.verify_client_mint_proof(legacy, expected_host_device_id="host").manual_connect
    claims = jwt.decode(proof, private.public_key(), algorithms=["ES256"], audience="host")
    for change in ({"manual_connect": 1}, {"manual_connect": "true"}, {"approved_only": True},
                   {"requested_role": "peer"}, {"pairing_proof": "x" * 43}):
        invalid = jwt.encode({**claims, **change}, private, algorithm="ES256", headers=jwt.get_unverified_header(proof))
        with pytest.raises(cp.ClientMintProofError) as exc:
            cp.verify_client_mint_proof(invalid, expected_host_device_id="host")
        assert exc.value.code == "invalid_claims"


def test_client_mint_proof_host_mint_response_and_direct_probe_proof():
    host_priv, host_pub = cp.generate_ed25519_keypair()
    host_pub_b64 = cp.ed25519_public_key_to_b64(host_pub)
    host_device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
    client_priv, client_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(client_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    other_priv, _ = cp.generate_dpop_keypair()
    _, client_enc_pub = cp.generate_x25519_keypair()
    client_enc_b64 = cp.x25519_public_key_to_b64(client_enc_pub)
    now = 1_750_000_000

    proof = cp.sign_client_mint_proof(
        client_priv,
        host_device_id=host_device_id,
        client_enc_pub=client_enc_b64,
        requested_role="peer",
        client_label="  Work Laptop  ",
        jti="cmint-1",
        ttl_s=60,
        now=now,
    )
    verified = cp.verify_client_mint_proof(
        proof,
        expected_host_device_id=host_device_id,
        expected_client_jwk=client_jwk,
        expected_client_jkt=client_jkt,
        expected_client_label="Work Laptop",
        now=now + 5,
    )
    assert verified.client_enc_pub == client_enc_b64
    assert verified.requested_role == "peer"
    assert verified.client_label == "Work Laptop"
    assert verified.jti == "cmint-1"

    # Reject client_label mismatch (v2 P3-5)
    with pytest.raises(cp.ClientMintProofError) as exc_lbl:
        cp.verify_client_mint_proof(
            proof,
            expected_host_device_id=host_device_id,
            expected_client_jwk=client_jwk,
            expected_client_jkt=client_jkt,
            expected_client_label="Spoofed Label",
            now=now + 5,
        )
    assert exc_lbl.value.code == "label_mismatch"

    # Reject wrong client key, wrong host_device_id, or excessive TTL
    with pytest.raises(cp.ClientMintProofError):
        cp.verify_client_mint_proof(
            proof,
            expected_host_device_id="dev_wrong_host",
            expected_client_jwk=client_jwk,
            expected_client_jkt=client_jkt,
            now=now,
        )
    forged_proof = cp.sign_client_mint_proof(
        other_priv,
        host_device_id=host_device_id,
        client_enc_pub=client_enc_b64,
        requested_role="peer",
        client_label="Work Laptop",
        now=now,
    )
    with pytest.raises(cp.ClientMintProofError):
        cp.verify_client_mint_proof(
            forged_proof,
            expected_host_device_id=host_device_id,
            expected_client_jwk=client_jwk,
            expected_client_jkt=client_jkt,
            now=now,
        )
    long_proof = cp.sign_client_mint_proof(
        client_priv,
        host_device_id=host_device_id,
        client_enc_pub=client_enc_b64,
        requested_role="client",
        client_label="Work Laptop",
        ttl_s=cp.MAX_CLIENT_MINT_PROOF_TTL_S + 30,
        now=now,
    )
    with pytest.raises(cp.ClientMintProofError) as exc_ttl:
        cp.verify_client_mint_proof(
            long_proof,
            expected_host_device_id=host_device_id,
            expected_client_jwk=client_jwk,
            expected_client_jkt=client_jkt,
            now=now,
        )
    assert exc_ttl.value.code == "ttl_too_long"

    # Host-signed mint response
    host_sig = cp.sign_host_mint_response(
        host_priv,
        host_device_id=host_device_id,
        client_jkt=client_jkt,
        aad_jti="jti-1",
        host_ephemeral_pub="eph",
        nonce="non",
        ciphertext="ct",
    )
    assert cp.verify_host_mint_response(
        host_pub_b64,
        host_sig,
        host_device_id=host_device_id,
        client_jkt=client_jkt,
        aad_jti="jti-1",
        host_ephemeral_pub="eph",
        nonce="non",
        ciphertext="ct",
    )
    assert not cp.verify_host_mint_response(
        host_pub_b64,
        host_sig,
        host_device_id=host_device_id,
        client_jkt=client_jkt,
        aad_jti="jti-1",
        host_ephemeral_pub="eph",
        nonce="non",
        ciphertext="ct-tampered",
    )

    # Direct probe Ed25519 challenge-response proof
    probe_sig = cp.sign_direct_probe_proof(host_priv, environment_id="env-1", challenge="chal-abc")
    assert cp.verify_direct_probe_proof(host_pub_b64, probe_sig, environment_id="env-1", challenge="chal-abc") is True
    assert cp.verify_direct_probe_proof(host_pub_b64, probe_sig, environment_id="env-1", challenge="chal-other") is False
    assert cp.verify_direct_probe_proof(host_pub_b64, probe_sig, environment_id="env-2", challenge="chal-abc") is False


def test_mutual_frame3_handshake_rekey_enforcement_and_dpop_ath():
    host_priv, host_pub = cp.generate_ed25519_keypair()
    host_device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
    host_pub_b64 = cp.ed25519_public_key_to_b64(host_pub)
    client_priv, client_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(client_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    wrong_priv, _ = cp.generate_dpop_keypair()

    c_eph_priv, c_hs = cp.client_start_handshake(client_jkt)
    h_hs, h_cipher, _ = cp.host_complete_handshake(
        c_hs.encode(),
        host_device_id=host_device_id,
        host_identity_priv=host_priv,
    )
    c_cipher = cp.client_finish_handshake(
        h_hs.encode(),
        client_eph_priv=c_eph_priv,
        client_hs=c_hs,
        host_device_id=host_device_id,
        host_public_key_ed25519=host_pub_b64,
    )
    auth_frame = cp.client_complete_handshake_auth(
        client_priv,
        host_device_id=host_device_id,
        client_hs=c_hs,
        host_hs=h_hs,
    )
    assert auth_frame.encode()[0] == cp.WIRE_HS_CLIENT_AUTH
    cp.host_verify_client_auth(
        auth_frame.encode(),
        client_jwk=client_jwk,
        host_device_id=host_device_id,
        client_hs=c_hs,
        host_hs=h_hs,
    )

    # Wrong EC private key MUST fail Frame 3 verification
    bad_auth = cp.client_complete_handshake_auth(
        wrong_priv,
        host_device_id=host_device_id,
        client_hs=c_hs,
        host_hs=h_hs,
    )
    with pytest.raises(cp.HandshakeError) as hs_exc:
        cp.host_verify_client_auth(
            bad_auth.encode(),
            client_jwk=client_jwk,
            host_device_id=host_device_id,
            client_hs=c_hs,
            host_hs=h_hs,
        )
    assert hs_exc.value.code == "invalid_client_signature"

    # TunnelCipher enforces rekey on age limit (> 3600s) and frame count limit
    c_cipher._created_at = time.monotonic() - (cp.TUNNEL_REKEY_MAX_SECONDS + 5)
    assert c_cipher.needs_rekey() is True
    with pytest.raises(cp.TunnelCipherError) as rekey_exc:
        c_cipher.encrypt(b"hello")
    assert rekey_exc.value.code == "rekey_required"

    h_cipher._send_seq = cp.TUNNEL_REKEY_MAX_FRAMES
    assert h_cipher.needs_rekey() is True
    with pytest.raises(cp.TunnelCipherError) as rekey_exc2:
        h_cipher.encrypt(b"hello")
    assert rekey_exc2.value.code == "rekey_required"

    # DPoP ath enforcement rejects missing or mismatched access_token
    now = 1_750_000_000
    no_ath = cp.create_dpop_proof(client_priv, "POST", "https://connect.nablanous.com/v1/devices/d/mint", iat=now)
    with pytest.raises(cp.DpopVerificationError) as ath_exc:
        cp.verify_dpop_proof(
            no_ath,
            "POST",
            "https://connect.nablanous.com/v1/devices/d/mint",
            now=now,
            expected_access_token="real-token",
        )
    assert ath_exc.value.code == "access_token_hash_mismatch"
