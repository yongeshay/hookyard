"use client";

import Link from "next/link";
import { useStore } from "./store";
import { Header } from "./Header";

/** A reachable database with no profiles yet. */
export function EmptyState() {
  const { access } = useStore();
  return (
    <>
      <Header />
      <main className="status-panel" id="main">
        <p className="eyebrow">Nothing here yet</p>
        <h1>No brand profiles</h1>
        <p>
          {access.readOnly
            ? "The database is connected, but it has no demo profiles to show. This Map is read-only because no owner passcode is set."
            : "The database is connected but empty. Create the first brand profile to get started."}
        </p>
        {access.canWrite && (
          <div className="form-actions">
            <Link href="/profiles/new" className="btn btn-primary">
              New profile
            </Link>
          </div>
        )}
      </main>
    </>
  );
}
