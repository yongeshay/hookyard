import { getAccess } from "@/lib/access";
import { getDataProvider, loadBootData } from "@/lib/data";
import { StoreProvider } from "@/components/store";
import { StatusPanel } from "@/components/StatusPanel";
import { StatusStrip } from "@/components/StatusStrip";
import type { WhiteLabelSettings } from "@/lib/data/types";

// Reads the session cookie and the database on every request: never prerendered.
export const dynamic = "force-dynamic";

// Sets the theme before first paint, avoiding a flash. Demo mode reads the browser's saved settings (or ?theme=);
// with a database the saved server settings win.
function themeScript(server: WhiteLabelSettings | null): string {
  if (server) {
    const theme = JSON.stringify(server.theme);
    const accent = JSON.stringify(server.accent);
    return `(function(){try{var t=${theme};if(t==='system'){t=matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'}document.documentElement.dataset.theme=t;var a=${accent};if(a&&a.toLowerCase()!=='#1f4fe0'){document.documentElement.style.setProperty('--accent-user',a)}}catch(e){}})();`;
  }
  return `(function(){try{var q=new URLSearchParams(location.search).get('theme');var s=JSON.parse(localStorage.getItem('hookyard:m1')||'null');var t=q||(s&&s.settings&&s.settings.theme)||'light';if(t==='system'){t=matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'}document.documentElement.dataset.theme=t;var a=s&&s.settings&&s.settings.accent;if(a&&a.toLowerCase()!=='#1f4fe0'){document.documentElement.style.setProperty('--accent-user',a)}}catch(e){}})();`;
}

export default async function AppLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  const access = await getAccess();
  if (access.locked) {
    return (
      <StatusPanel
        title="Sign in required"
        message="This Map is private."
        action={{ href: "/login", label: "Go to sign-in" }}
      />
    );
  }
  const provider = getDataProvider(process.env, { demoOnly: access.readOnly, readOnly: !access.canWrite });
  const boot = await loadBootData(provider, {
    gated: access.gated,
    readOnly: access.readOnly,
    canWrite: access.canWrite,
  });
  if (boot.status === "error") {
    return (
      <StatusPanel
        title="Cannot load the data"
        message={boot.error?.message ?? "The database returned an error."}
        hint={boot.error?.hint}
        retry
        signOut={access.gated}
      />
    );
  }
  return (
    <>
      <script dangerouslySetInnerHTML={{ __html: themeScript(boot.provider === "postgres" ? boot.settings : null) }} />
      <StoreProvider boot={boot}>
        {children}
        <StatusStrip />
      </StoreProvider>
    </>
  );
}
