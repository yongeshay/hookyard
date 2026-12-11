/**
 * Postgres client (server only). The connection string is read from the environment here and nowhere else;
 * it is never logged, returned or put in an error message.
 * Uses "postgres" (postgres.js): small, no native code, works with Neon's pooled (pgbouncer) URL.
 */
import postgres from "postgres";

export type Sql = ReturnType<typeof postgres>;

const clients = new Map<string, Sql>();

export interface ClientOptions {
  /** Test isolation: put every statement in this schema (search_path). */
  schema?: string;
}

export function getSql(url: string, opts: ClientOptions = {}): Sql {
  const key = `${opts.schema ?? ""}|${url}`;
  const hit = clients.get(key);
  if (hit) return hit;
  const sql = postgres(url, {
    max: 3,
    idle_timeout: 20,
    connect_timeout: 10,
    prepare: false, // pooled connections (pgbouncer) do not keep prepared statements
    onnotice: () => {},
    connection: opts.schema ? { search_path: opts.schema } : {},
  });
  clients.set(key, sql);
  return sql;
}

/** Closes and forgets every cached client (tests). */
export async function closeAll(): Promise<void> {
  const all = [...clients.values()];
  clients.clear();
  await Promise.all(all.map((c) => c.end({ timeout: 2 })));
}

/** A failure the visitor can be told about (validation, not found). Never contains secrets. */
export class DataError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "DataError";
  }
}

export class ProviderNotConfiguredError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ProviderNotConfiguredError";
  }
}

/** Turns any database failure into text that is safe to show: no host, user or connection string. */
export function describeDbError(e: unknown): { message: string; hint?: string } {
  if (e instanceof ProviderNotConfiguredError) return { message: e.message };
  const code = typeof e === "object" && e !== null && "code" in e ? String((e as { code: unknown }).code) : "";
  if (code === "42P01" || code === "42703") {
    return {
      message: "The database is reachable but its tables are missing or out of date.",
      hint: 'Run the "db-migrate" workflow on GitHub Actions (or ci/db_migrate.py) to create them.',
    };
  }
  if (code === "28P01" || code === "28000") {
    return {
      message: "The database refused the login.",
      hint: "Check DATABASE_URL in the Vercel project settings.",
    };
  }
  if (["ECONNREFUSED", "ENOTFOUND", "ETIMEDOUT", "CONNECT_TIMEOUT", "ECONNRESET", "CONNECTION_CLOSED", "CONNECTION_ENDED"].includes(code)) {
    return {
      message: "The database cannot be reached right now.",
      hint: "It may be waking up (free databases pause when idle). Try again in a few seconds.",
    };
  }
  return { message: "The database returned an error.", hint: code ? `Error code ${code}.` : undefined };
}
