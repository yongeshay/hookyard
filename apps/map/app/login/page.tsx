import { redirect } from "next/navigation";
import { getAccess } from "@/lib/access";
import { getPasscode, safeNext } from "@/lib/auth";

export const metadata = { title: "Sign in" };
export const dynamic = "force-dynamic";

const MESSAGES: Record<string, string> = {
  bad: "That passcode is not right.",
  rate: "Too many tries. Wait a few minutes and try again.",
};

export default async function LoginPage({ searchParams }: { searchParams: Promise<{ error?: string; next?: string }> }) {
  const sp = await searchParams;
  if (!getPasscode()) redirect("/");
  const access = await getAccess();
  if (!access.locked) redirect(safeNext(sp.next));
  const error = sp.error ? MESSAGES[sp.error] : undefined;
  return (
    <main className="status-panel" id="main">
      <p className="eyebrow">Owner sign-in</p>
      <h1>Enter the passcode</h1>
      <p className="note">This Map is private. Visitors without the passcode see nothing.</p>
      <form className="form" method="post" action="/api/login">
        <input type="hidden" name="next" value={safeNext(sp.next)} />
        <div className="field">
          <label htmlFor="passcode">Passcode</label>
          <input id="passcode" name="passcode" type="password" autoComplete="current-password" required autoFocus />
        </div>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <div className="form-actions">
          <button type="submit" className="btn btn-primary">
            Sign in
          </button>
        </div>
      </form>
    </main>
  );
}
