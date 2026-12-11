/**
 * Data-access entry point (server only).
 * Postgres is used when DATABASE_URL is set and HOOKYARD_DATA_PROVIDER is not "demo"; otherwise demo data.
 */
import { DEFAULT_SETTINGS } from "./catalog";
import { describeDbError } from "./db";
import { createDemoProvider, demoSystemStatus } from "./demo";
import { createPostgresProvider, type PostgresProviderOptions } from "./postgres";
import type { AccessInfo, BootData, DataProvider, ProviderKind } from "./types";

type Env = Record<string, string | undefined>;

export function providerKind(env: Env = process.env): ProviderKind {
  const url = env.DATABASE_URL?.trim();
  const choice = env.HOOKYARD_DATA_PROVIDER?.trim().toLowerCase();
  return url && choice !== "demo" ? "postgres" : "demo";
}

export function getDataProvider(env: Env = process.env, opts: PostgresProviderOptions = {}): DataProvider {
  return providerKind(env) === "postgres" ? createPostgresProvider(env, opts) : createDemoProvider();
}

function defaultAccess(provider: DataProvider): AccessInfo {
  return provider.kind === "demo"
    ? { gated: false, readOnly: false, canWrite: true }
    : { gated: false, readOnly: true, canWrite: false };
}

/**
 * Everything the app shell needs at start: settings, profiles and one snapshot per profile.
 * Never throws: an unreachable database comes back as status "error" (plain panel, not a crash),
 * a reachable database with no profiles as status "empty".
 */
export async function loadBootData(
  provider: DataProvider = getDataProvider(),
  access: AccessInfo = defaultAccess(provider),
): Promise<BootData> {
  try {
    const [settings, profiles] = await Promise.all([provider.getSettings(), provider.listProfiles()]);
    const [snapshots, system] = await Promise.all([
      Promise.all(profiles.map(async (p) => [p.id, await provider.getMapSnapshot(p.id)] as const)).then(Object.fromEntries),
      provider.getSystemStatus ? provider.getSystemStatus() : Promise.resolve(demoSystemStatus()),
    ]);
    return { provider: provider.kind, status: profiles.length ? "ok" : "empty", access, settings, profiles, snapshots, system };
  } catch (e) {
    const error = describeDbError(e);
    console.error("[hookyard] data provider failed:", e instanceof Error ? `${e.name} ${(e as { code?: string }).code ?? ""}` : "unknown");
    return {
      provider: provider.kind,
      status: "error",
      error,
      access,
      settings: { ...DEFAULT_SETTINGS },
      profiles: [],
      snapshots: {},
      system: { ...demoSystemStatus(), sandbox: true },
    };
  }
}

export type * from "./types";
