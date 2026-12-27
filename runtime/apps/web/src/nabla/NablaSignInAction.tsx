import { useAtomValue } from "@effect/atom-react";
import type { EnvironmentId, ProviderInstanceId } from "@nabla-engine/contracts";
import { useNavigate } from "@tanstack/react-router";

import { Button } from "../components/ui/button";
import { providersIgnoringCheckedAtAtom } from "../state/server";

/**
 * `Sign in` beside the line of a turn that failed for want of one. It opens the sign-in of the
 * account that turn ran on, and is gone once that account is signed in.
 */
export function NablaSignInAction({
  environmentId,
  instanceId,
}: {
  readonly environmentId: EnvironmentId;
  readonly instanceId: ProviderInstanceId;
}) {
  const navigate = useNavigate();
  const provider = useAtomValue(providersIgnoringCheckedAtAtom(environmentId)).find(
    (row) => row.instanceId === instanceId,
  );
  if (!provider || provider.auth.status === "authenticated") return null;
  return (
    <Button
      type="button"
      size="xs"
      variant="secondary"
      onClick={() =>
        void navigate({
          to: "/settings/providers",
          search: { environmentId, instanceId, providerDriver: provider.driver },
        })
      }
    >
      Sign in
    </Button>
  );
}
