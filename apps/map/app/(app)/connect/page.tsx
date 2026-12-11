import { getAccess } from "@/lib/access";
import { getDataProvider } from "@/lib/data";
import { tokenKeyConfigured } from "@/lib/tokens";
import { ConnectView } from "@/components/ConnectView";
import type { PlatformAccount } from "@/lib/data/types";

export const metadata = { title: "Connect" };

export default async function ConnectPage() {
  const access = await getAccess();
  let accounts: PlatformAccount[] = [];
  let loadError = false;
  if (access.canWrite) {
    try {
      const provider = getDataProvider();
      accounts = provider.listPlatformAccounts ? await provider.listPlatformAccounts() : [];
    } catch {
      loadError = true;
    }
  }
  return <ConnectView accounts={accounts} tokenKey={tokenKeyConfigured()} ownerOnly={!access.canWrite} loadError={loadError} />;
}
