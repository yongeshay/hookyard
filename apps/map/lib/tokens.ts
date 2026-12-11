/**
 * Server-side encryption of platform tokens (OAuth access and refresh tokens), for platform_credentials
 * (migration 006, key_version added by 007). AES-256-GCM through Web Crypto, key from env HOOKYARD_TOKEN_KEY.
 *
 * - HOOKYARD_TOKEN_KEY: 32 random bytes, base64 or base64url (for example `openssl rand -base64 32`).
 * - HOOKYARD_TOKEN_KEY_VERSION: optional positive integer, default 1. Stored next to each ciphertext, so a
 *   rotated key is detected instead of producing garbage.
 * - No key, no storage: every function refuses (TokenKeyError) rather than storing a token in the clear.
 * - The ciphertext is bound to the account (provider, profile, account ref) as additional data, so a ciphertext
 *   copied onto another row does not decrypt.
 *
 * Nothing in this file logs or returns a key or a plaintext token except decryptToken's return value.
 */
import type { ConnectProvider } from "./data/types";

type Env = Record<string, string | undefined>;

export class TokenKeyError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "TokenKeyError";
  }
}

export interface TokenBinding {
  provider: ConnectProvider;
  profileId: string;
  /** platform_accounts.id (social) or ad_accounts.id (meta_ads), as text: platform_credentials.account_ref. */
  accountRef: string;
}

export interface SealedToken {
  /** "v1.<iv base64>.<ciphertext+tag base64>" */
  ciphertext: string;
  keyVersion: number;
}

const FORMAT = "v1";

function b64decode(s: string): Uint8Array {
  const norm = s.trim().replace(/-/g, "+").replace(/_/g, "/");
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(norm)) throw new TokenKeyError("HOOKYARD_TOKEN_KEY is not base64.");
  return new Uint8Array(Buffer.from(norm, "base64"));
}

const b64 = (b: Uint8Array): string => Buffer.from(b).toString("base64");

export function tokenKeyConfigured(env: Env = process.env): boolean {
  try {
    readKey(env);
    return true;
  } catch {
    return false;
  }
}

function readKey(env: Env): { raw: Uint8Array; version: number } {
  const v = env.HOOKYARD_TOKEN_KEY?.trim();
  if (!v) throw new TokenKeyError("HOOKYARD_TOKEN_KEY is not set: refusing to store or read platform tokens.");
  const raw = b64decode(v);
  if (raw.length !== 32) throw new TokenKeyError("HOOKYARD_TOKEN_KEY must be 32 bytes (base64 of 32 random bytes).");
  const verText = env.HOOKYARD_TOKEN_KEY_VERSION?.trim() || "1";
  if (!/^[1-9][0-9]{0,5}$/.test(verText)) throw new TokenKeyError("HOOKYARD_TOKEN_KEY_VERSION must be a positive integer.");
  return { raw, version: Number(verText) };
}

async function importKey(raw: Uint8Array): Promise<CryptoKey> {
  return crypto.subtle.importKey("raw", raw as BufferSource, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}

function aad(b: TokenBinding): Uint8Array {
  return new TextEncoder().encode(`hookyard:token:${b.provider}:${b.profileId}:${b.accountRef}`);
}

export async function encryptToken(plaintext: string, binding: TokenBinding, env: Env = process.env): Promise<SealedToken> {
  const { raw, version } = readKey(env);
  if (typeof plaintext !== "string" || plaintext.length === 0) throw new Error("Nothing to encrypt.");
  if (plaintext.length > 16_384) throw new Error("Token is too long.");
  const key = await importKey(raw);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(
    await crypto.subtle.encrypt(
      { name: "AES-GCM", iv: iv as BufferSource, additionalData: aad(binding) as BufferSource },
      key,
      new TextEncoder().encode(plaintext) as BufferSource,
    ),
  );
  return { ciphertext: `${FORMAT}.${b64(iv)}.${b64(ct)}`, keyVersion: version };
}

export async function decryptToken(sealed: SealedToken, binding: TokenBinding, env: Env = process.env): Promise<string> {
  const { raw, version } = readKey(env);
  if (sealed.keyVersion !== version) {
    throw new TokenKeyError(`Token was sealed with key version ${sealed.keyVersion}, the current key is version ${version}.`);
  }
  const parts = String(sealed.ciphertext).split(".");
  if (parts.length !== 3 || parts[0] !== FORMAT) throw new Error("Unknown token format.");
  const iv = new Uint8Array(Buffer.from(parts[1], "base64"));
  const ct = new Uint8Array(Buffer.from(parts[2], "base64"));
  if (iv.length !== 12 || ct.length < 17) throw new Error("Unknown token format.");
  const key = await importKey(raw);
  try {
    const pt = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: iv as BufferSource, additionalData: aad(binding) as BufferSource },
      key,
      ct as BufferSource,
    );
    return new TextDecoder().decode(pt);
  } catch {
    throw new Error("Token could not be decrypted (wrong key or wrong account).");
  }
}

/** Minimal SQL surface used to store a token (the `postgres` client satisfies it). */
export type TokenSql = (strings: TemplateStringsArray, ...values: unknown[]) => Promise<unknown[]>;

export interface StoreTokenInput extends TokenBinding {
  scopes: string[];
  accessToken: string;
  refreshToken?: string | null;
  expiresAt: Date | null;
}

/**
 * Encrypts and upserts tokens into platform_credentials (one row per provider, profile and account). Refuses
 * (TokenKeyError) before touching the database when HOOKYARD_TOKEN_KEY is absent. Not wired to any route yet: the
 * Connect page is a placeholder until the owner creates the developer apps (see docs/PROGRESS.md, Parking lot).
 * The ciphertext text ("v1.<iv>.<ct>") is stored as UTF-8 bytes in the bytea columns.
 */
export async function storePlatformToken(sql: TokenSql, input: StoreTokenInput, env: Env = process.env): Promise<void> {
  const access = await encryptToken(input.accessToken, input, env);
  const refresh = input.refreshToken ? await encryptToken(input.refreshToken, input, env) : null;
  if (!/^[1-9][0-9]{0,17}$/.test(input.profileId) || !/^[1-9][0-9]{0,17}$/.test(input.accountRef)) {
    throw new Error("Unknown account.");
  }
  await sql`
    insert into platform_credentials (profile_id, provider, account_ref, access_token_enc, refresh_token_enc,
                                      expires_at, scopes, key_id, key_version, status)
    values (${input.profileId}::bigint, ${input.provider}, ${input.accountRef},
            ${Buffer.from(access.ciphertext, "utf8")}, ${refresh ? Buffer.from(refresh.ciphertext, "utf8") : null},
            ${input.expiresAt}, ${input.scopes}::text[], ${"HOOKYARD_TOKEN_KEY"}, ${access.keyVersion}, 'connected')
    on conflict (provider, profile_id, account_ref) do update set
      access_token_enc = excluded.access_token_enc, refresh_token_enc = excluded.refresh_token_enc,
      expires_at = excluded.expires_at, scopes = excluded.scopes, key_id = excluded.key_id,
      key_version = excluded.key_version, status = 'connected', updated_at = now()`;
}

/** Reads back a sealed value stored by storePlatformToken (bytea -> "v1.<iv>.<ct>"). */
export function sealedFromBytes(bytes: Uint8Array, keyVersion: number): SealedToken {
  return { ciphertext: Buffer.from(bytes).toString("utf8"), keyVersion };
}
