/** A plain full-page notice (database error, sign-in needed). No data and no store behind it. */
export function StatusPanel({
  title,
  message,
  hint,
  retry,
  signOut,
  action,
}: {
  title: string;
  message: string;
  hint?: string;
  retry?: boolean;
  signOut?: boolean;
  action?: { href: string; label: string };
}) {
  return (
    <main className="status-panel" id="main" role="alert">
      <h1>{title}</h1>
      <p>{message}</p>
      {hint && <p className="hint">{hint}</p>}
      <div className="form-actions">
        {retry && (
          <a className="btn btn-primary" href="">
            Try again
          </a>
        )}
        {action && (
          <a className="btn btn-primary" href={action.href}>
            {action.label}
          </a>
        )}
        {signOut && (
          <form method="post" action="/api/logout">
            <button type="submit" className="btn btn-ghost">
              Sign out
            </button>
          </form>
        )}
      </div>
    </main>
  );
}
