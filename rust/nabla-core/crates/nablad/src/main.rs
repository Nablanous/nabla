//! `nablad` 의 입구 — 명령줄을 읽어 데몬을 띄운다. 묶은 주소는 stdout 의 JSON 한 줄(`{"event":"listening",…}`)로 알린다(`--port 0` 이면
//! 운영체제가 고른 포트다). 끝나는 길은 둘이다: Ctrl+C, 그리고 `--exit-on-stdin-eof` 를 주면 stdin 이 닫힐 때(데스크톱 셸이 쥔 파이프가 끊기면 —
//! 셸이 죽어도 데몬이 남지 않는다, D146). 끝날 때는 새 연결을 받지 않고 흐름을 닫고 터미널을 거둔 뒤(`nablad::serve`, 시간 상한이 있다)
//! `nablad: stopped` 를 적고 나간다.
//!
//! Windows 에서는 이 프로세스를 kill-on-close Job Object 에 넣는다 — 띄운 자식이 처음부터 그 job 안에서 태어나 데몬이 어떻게 끝나든(죽어도)
//! 함께 끝난다. 그 job 의 핸들은 **프로세스가 끝날 때까지 쥔다**: 먼저 놓으면 마지막 핸들이 닫히며 이 프로세스까지 끝나 정리와 마지막 줄이 사라진다.
//! 그래서 `main` 은 돌아오지 않고 `std::process::exit` 로 나간다(OS 가 핸들을 닫으며 남은 자식을 끝낸다).

use std::io::Write;
use std::net::{IpAddr, SocketAddr};
use std::path::PathBuf;

use clap::Parser;
use nabla_core::job_object::JobObject;
use nablad::{AppState, Config};
use tokio::io::AsyncReadExt;

#[derive(Debug, Parser)]
#[command(name = "nablad", version, about = "Nabla local daemon: native routes in Rust, the rest proxied to the Python backend")]
struct Args {
    /// Loopback address to bind.
    #[arg(long, default_value = "127.0.0.1")]
    host: IpAddr,
    /// Port to bind (0 picks a free port and prints it).
    #[arg(long, default_value_t = 0)]
    port: u16,
    /// Nabla data root (NABLA_ROOT): registry/, runs/, memory/, config/.
    #[arg(long, env = "NABLA_ROOT")]
    root: PathBuf,
    /// Built model catalog to price calls with (defaults to <root>/registry/model-catalog.json).
    #[arg(long)]
    catalog: Option<PathBuf>,
    /// Built frontend folder (frontend/dist) to serve with precompressed .br assets.
    #[arg(long)]
    frontend_dist: Option<PathBuf>,
    /// Python backend that answers every /api route this daemon does not serve natively.
    #[arg(long)]
    upstream: Option<reqwest::Url>,
    /// Bearer token for /api requests (at least 16 characters). Prefer the environment variable over the flag.
    #[arg(long, env = "NABLAD_INSTANCE_TOKEN", hide_env_values = true)]
    instance_token: String,
    /// Label reported by /health (defaults to a random id).
    #[arg(long)]
    instance: Option<String>,
    /// Environment variable name that terminals must not inherit (repeat it, or pass a comma-separated list in NABLAD_STRIP_ENV).
    /// The launcher passes the names it loaded from .env and the OS keyring; this daemon never reads .env itself.
    #[arg(long = "strip-env", env = "NABLAD_STRIP_ENV", value_delimiter = ',')]
    strip_env: Vec<String>,
    /// Another data root whose runs/ the usage cost also reads (the preview's history; the data root wins for the same run).
    #[arg(long, env = "NABLA_USAGE_HISTORY_ROOT")]
    usage_history_root: Option<PathBuf>,
    /// Always answer usage cost from the Python backend (set this when the Nabla database index is in use).
    #[arg(long)]
    delegate_usage: bool,
    /// Exit when stdin reaches end of file (the desktop shell's lifeline).
    #[arg(long)]
    exit_on_stdin_eof: bool,
    /// Do not place this process and its children in a kill-on-close Job Object (Windows).
    #[arg(long)]
    no_job: bool,
}

async fn stdin_closed() {
    let mut stdin = tokio::io::stdin();
    let mut buf = [0u8; 256];
    loop {
        match stdin.read(&mut buf).await {
            Ok(0) | Err(_) => return,
            Ok(_) => continue,
        }
    }
}

async fn shutdown_signal(watch_stdin: bool) {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    if watch_stdin {
        tokio::select! {
            _ = ctrl_c => {},
            _ = stdin_closed() => {},
        }
    } else {
        ctrl_c.await;
    }
}

/// 나간다 — 남은 출력을 내보내고, 쥔 job 핸들을 놓지 않은 채로(모듈 머리의 까닭) 프로세스를 끝낸다.
fn exit_now(code: i32) -> ! {
    let _ = std::io::stdout().flush();
    let _ = std::io::stderr().flush();
    std::process::exit(code)
}

fn main() {
    let args = Args::parse();
    let config = Config {
        host: args.host,
        port: args.port,
        root: args.root,
        catalog: args.catalog,
        frontend_dist: args.frontend_dist,
        upstream: args.upstream,
        instance_token: args.instance_token,
        instance: args.instance.unwrap_or_else(|| format!("nablad-{}", uuid::Uuid::new_v4().simple())),
        private_env: args.strip_env.into_iter().map(|n| n.trim().to_owned()).filter(|n| !n.is_empty()).collect(),
        usage_history_root: args.usage_history_root.filter(|p| !p.as_os_str().is_empty()),
        delegate_usage: args.delegate_usage,
    };
    if let Err(e) = config.validate() {
        eprintln!("nablad: {e}");
        exit_now(2);
    }
    // 프로세스가 끝날 때까지 쥔다 — 이 값은 떨어뜨리지 않는다(`exit_now` 가 소멸자 없이 나간다)
    let _job: Option<JobObject> = if args.no_job {
        None
    } else {
        match JobObject::new_kill_on_close() {
            Ok(job) => {
                if let Err(e) = job.assign_current_process() {
                    eprintln!("nablad: children are not tied to this process ({e})");
                }
                Some(job)
            }
            Err(e) => {
                eprintln!("nablad: no job object ({e})");
                None
            }
        }
    };
    let runtime = match tokio::runtime::Builder::new_multi_thread().enable_all().build() {
        Ok(rt) => rt,
        Err(e) => {
            eprintln!("nablad: the runtime did not start ({e})");
            exit_now(1);
        }
    };
    let code = runtime.block_on(async move {
        let addr = SocketAddr::new(config.host, config.port);
        let listener = match tokio::net::TcpListener::bind(addr).await {
            Ok(l) => l,
            Err(e) => {
                eprintln!("nablad: could not bind {addr} ({e})");
                return 1;
            }
        };
        let bound = listener.local_addr().map(|a| a.to_string()).unwrap_or_default();
        println!("{}", serde_json::json!({"event": "listening", "addr": bound, "instance": config.instance}));
        let _ = std::io::stdout().flush();
        let state = AppState::new(config);
        match nablad::serve(state, listener, shutdown_signal(args.exit_on_stdin_eof)).await {
            Ok(()) => 0,
            Err(e) => {
                eprintln!("nablad: the server stopped with an error ({e})");
                1
            }
        }
    });
    runtime.shutdown_timeout(std::time::Duration::from_secs(2));
    if code == 0 {
        eprintln!("nablad: stopped");
    }
    exit_now(code)
}
