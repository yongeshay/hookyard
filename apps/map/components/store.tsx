"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { createProfileAction, decideApprovalAction, saveSettingsAction, setPresenterPickedAction, startMakingAction } from "@/app/actions";
import { DEFAULT_SETTINGS, DEPARTMENT_IDS } from "@/lib/data/catalog";
import { applyDecisions, emptySnapshot, profileFromInput } from "@/lib/data/derive";
import { weekWindow } from "@/lib/data/week";
import { effectiveDecisions, optimisticReducer, type Optimistic } from "@/lib/approve-state";
import type {
  AccessInfo,
  BootData,
  BrandProfile,
  Decision,
  DepartmentId,
  MapSnapshot,
  NewProfileInput,
  StatsScope,
  SystemStatus,
  VideoTile,
  WhiteLabelSettings,
} from "@/lib/data/types";

const STORAGE_KEY = "hookyard:m1";

interface Persisted {
  settings: WhiteLabelSettings;
  addedProfiles: BrandProfile[];
  activeId: string | null;
  decisions: Record<string, Record<string, Decision>>;
  picks: Record<string, Record<string, boolean>>;
}

export type WriteResult = { ok: true } | { ok: false; error: string };

interface Store {
  provider: BootData["provider"];
  /** Demo provider: edits live in this browser only. */
  isDemo: boolean;
  /** Database provider: edits are saved on the server. */
  remote: boolean;
  access: AccessInfo;
  hasProfiles: boolean;
  /** A server write is in flight. */
  busy: boolean;
  /** The last server write failed with this message. */
  actionError: string | null;
  saveSettings: () => Promise<WriteResult>;
  settings: WhiteLabelSettings;
  updateSettings: (patch: Partial<WhiteLabelSettings>) => void;
  resetSettings: () => void;
  profiles: BrandProfile[];
  activeId: string;
  setActiveId: (id: string) => void;
  addProfile: (input: NewProfileInput) => Promise<({ ok: true; id: string } | { ok: false; error: string })>;
  /** Snapshot with the owner's local decisions applied. */
  snapshot: MapSnapshot;
  /** Snapshot as the provider returned it. */
  rawSnapshot: MapSnapshot;
  decisions: Record<string, Decision>;
  decide: (approvalId: string, decision: Decision | null) => void;
  togglePresenter: (presenterId: string) => void;
  /** "This week" or "All time" for the headline figures and the wall. */
  scope: StatsScope;
  setScope: (s: StatsScope) => void;
  /** Queue the pipeline's first job for the active profile. */
  startMaking: () => Promise<{ ok: true; alreadyQueued: boolean } | { ok: false; error: string }>;
  openDept: DepartmentId | null;
  openDepartment: (id: DepartmentId) => void;
  closeDepartment: () => void;
  /** Optimistic approval taps (database provider): saving, saved or failed with an error. */
  optimistic: Optimistic;
  dismissFailed: (approvalId: string) => void;
  system: SystemStatus;
  /** Tour mode is running: detail panels do not take focus and the map is framed for the tour. */
  tourActive: boolean;
  setTourActive: (on: boolean) => void;
  /** Video player sheet. */
  video: VideoTile | null;
  openVideo: (v: VideoTile) => void;
  closeVideo: () => void;
}

const Ctx = createContext<Store | null>(null);

export interface TourApi {
  start: (opts?: { beat?: number | string; paused?: boolean }) => void;
  goTo: (beat: number | string) => boolean;
  play: () => void;
  pause: () => void;
  next: () => void;
  prev: () => void;
  exit: () => void;
  state: () => Record<string, unknown>;
}

declare global {
  interface Window {
    hookyard?: {
      openDepartment: (id: DepartmentId) => void;
      closeDepartment: () => void;
      departments: DepartmentId[];
      tour?: TourApi;
    };
  }
}

function readHashDept(): DepartmentId | null {
  if (typeof window === "undefined") return null;
  const m = window.location.hash.match(/dept=([a-z]+)/);
  const id = m?.[1] as DepartmentId | undefined;
  return id && DEPARTMENT_IDS.includes(id) ? id : null;
}

export function StoreProvider({ boot, children }: { boot: BootData; children: React.ReactNode }) {
  const [state, setState] = useState<Persisted>({
    settings: boot.settings,
    addedProfiles: [],
    activeId: null,
    decisions: {},
    picks: {},
  });
  const [openDept, setOpenDept] = useState<DepartmentId | null>(null);
  const [tourActive, setTourActive] = useState(false);
  const [video, setVideo] = useState<VideoTile | null>(null);
  const [optimistic, dispatchOpt] = useReducer(optimisticReducer, {});
  const [busy, setBusy] = useState(false);
  const [scope, setScope] = useState<StatsScope>("week");
  const [actionError, setActionError] = useState<string | null>(null);
  const loaded = useRef(false);
  const remote = boot.provider === "postgres";

  // Load persisted local state (demo mode keeps everything in the browser).
  useEffect(() => {
    let next: Persisted | null = null;
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (raw) next = { ...JSON.parse(raw) } as Persisted;
      // With a database the server is the source of truth: only the chosen profile is remembered here.
      if (remote && next) next = { activeId: next.activeId ?? null } as Persisted;
    } catch {
      next = null;
    }
    const params = new URLSearchParams(window.location.search);
    const theme = params.get("theme");
    loaded.current = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- hydrate from localStorage after mount
    setState((s) => {
      const merged = next ? { ...s, ...next, settings: { ...s.settings, ...next.settings } } : s;
      if (!remote && (theme === "dark" || theme === "light")) merged.settings = { ...merged.settings, theme };
      return merged;
    });
    setOpenDept(readHashDept());
    const onHash = () => setOpenDept(readHashDept());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [remote]);

  // With a database, saved settings arriving from the server replace the local copy.
  const bootSettingsKey = JSON.stringify(boot.settings);
  const lastBootSettings = useRef(bootSettingsKey);
  useEffect(() => {
    if (!remote || lastBootSettings.current === bootSettingsKey) return;
    lastBootSettings.current = bootSettingsKey;
    setState((s) => ({ ...s, settings: JSON.parse(bootSettingsKey) as WhiteLabelSettings }));
  }, [remote, bootSettingsKey]);

  useEffect(() => {
    if (!loaded.current) return;
    try {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify(remote ? { activeId: state.activeId } : state),
      );
    } catch {
      /* storage full or blocked: keep working in memory */
    }
  }, [state, remote]);

  // Apply white-label theme and accent live.
  useEffect(() => {
    const root = document.documentElement;
    const { theme, accent } = state.settings;
    const dark =
      theme === "dark" || (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    root.dataset.theme = dark ? "dark" : "light";
    if (accent && accent.toLowerCase() !== DEFAULT_SETTINGS.accent) root.style.setProperty("--accent-user", accent);
    else root.style.removeProperty("--accent-user");
    document.title = `${state.settings.appName} · Map`;
  }, [state.settings]);

  const profiles = useMemo(
    () => (remote ? boot.profiles : [...boot.profiles, ...state.addedProfiles]),
    [remote, boot.profiles, state.addedProfiles],
  );
  const hasProfiles = profiles.length > 0;
  const activeId = !hasProfiles
    ? ""
    : state.activeId && profiles.some((p) => p.id === state.activeId)
      ? state.activeId
      : profiles[0].id;

  const rawSnapshot = useMemo(() => {
    const existing = boot.snapshots[activeId];
    if (existing) return existing;
    const base = { provider: boot.provider, mode: "sandbox" as const, generatedAt: new Date(0).toISOString(), window: weekWindow(0, "UTC") };
    if (!hasProfiles) {
      // Placeholder for the empty database: zeros, no profile. Pages show the empty state instead.
      const none: BrandProfile = {
        id: "",
        name: "",
        product: "",
        brief: "",
        productUrl: "",
        voiceNotes: "",
        allowedClaims: [],
        inputs: { brief: "missing", product: "missing", pastAds: "missing", trends: "missing", reviews: "missing", voice: "missing", library: "missing", adAccount: "missing" },
        createdAt: base.generatedAt,
        isDemo: false,
      };
      return emptySnapshot(none, [], base);
    }
    const first = boot.snapshots[boot.profiles[0]?.id];
    const profile = profiles.find((p) => p.id === activeId)!;
    return emptySnapshot(profile, first?.agents ?? [], first ?? { ...base });
  }, [activeId, boot, profiles, hasProfiles]);

  // Saved optimistic taps are dropped once the server snapshot shows the same state.
  useEffect(() => {
    dispatchOpt({ type: "reconcile", open: rawSnapshot.approvals, approvedIds: (rawSnapshot.approved ?? []).map((a) => a.id) });
  }, [rawSnapshot]);

  const decisions = useMemo<Record<string, Decision>>(() => {
    if (remote) {
      const server = Object.fromEntries(rawSnapshot.approvals.filter((a) => a.snoozed).map((a) => [a.id, "snoozed" as const]));
      return effectiveDecisions(server, optimistic);
    }
    return state.decisions[activeId] ?? {};
  }, [remote, rawSnapshot, state.decisions, activeId, optimistic]);
  const snapshot = useMemo(
    () => applyDecisions(rawSnapshot, decisions, remote ? {} : (state.picks[activeId] ?? {})),
    [remote, rawSnapshot, decisions, state.picks, activeId],
  );

  const write = useCallback(async (fn: () => Promise<{ ok: true } | { ok: false; error: string }>): Promise<WriteResult> => {
    setBusy(true);
    setActionError(null);
    try {
      const res = await fn();
      if (!res.ok) setActionError(res.error);
      return res.ok ? { ok: true } : { ok: false, error: res.error };
    } catch {
      const error = "Could not reach the server. Try again.";
      setActionError(error);
      return { ok: false, error };
    } finally {
      setBusy(false);
    }
  }, []);

  const saveSettings = useCallback(
    () => write(() => saveSettingsAction(state.settings)),
    [write, state.settings],
  );

  const updateSettings = useCallback(
    (patch: Partial<WhiteLabelSettings>) => setState((s) => ({ ...s, settings: { ...s.settings, ...patch } })),
    [],
  );
  const resetSettings = useCallback(() => setState((s) => ({ ...s, settings: { ...DEFAULT_SETTINGS } })), []);
  const setActiveId = useCallback((id: string) => setState((s) => ({ ...s, activeId: id })), []);

  const addProfile = useCallback(
    async (input: NewProfileInput): Promise<{ ok: true; id: string } | { ok: false; error: string }> => {
      if (remote) {
        setBusy(true);
        setActionError(null);
        try {
          const res = await createProfileAction(input);
          if (!res.ok) {
            setActionError(res.error);
            return { ok: false, error: res.error };
          }
          setState((s) => ({ ...s, activeId: res.value.id }));
          return { ok: true, id: res.value.id };
        } catch {
          const error = "Could not reach the server. Try again.";
          setActionError(error);
          return { ok: false, error };
        } finally {
          setBusy(false);
        }
      }
      const id = `local-${Date.now().toString(36)}`;
      const profile = profileFromInput(input, id, boot.provider === "demo");
      setState((s) => ({ ...s, addedProfiles: [...s.addedProfiles, profile], activeId: id }));
      return { ok: true, id };
    },
    [boot.provider, remote],
  );

  const decide = useCallback(
    (approvalId: string, decision: Decision | null) => {
      if (remote) {
        // Optimistic: the card moves at once; a failed write brings it back with the error.
        const choice = decision ?? "pending";
        dispatchOpt({ type: "start", id: approvalId, choice });
        decideApprovalAction(activeId, approvalId, choice)
          .then((res) =>
            dispatchOpt(res.ok ? { type: "success", id: approvalId } : { type: "fail", id: approvalId, error: res.error }),
          )
          .catch(() => dispatchOpt({ type: "fail", id: approvalId, error: "Could not reach the server. Try again." }));
        return;
      }
      setState((s) => {
        const mine = { ...(s.decisions[activeId] ?? {}) };
        if (decision) mine[approvalId] = decision;
        else delete mine[approvalId];
        return { ...s, decisions: { ...s.decisions, [activeId]: mine } };
      });
    },
    [activeId, remote],
  );
  const dismissFailed = useCallback((id: string) => dispatchOpt({ type: "dismiss", id }), []);

  const togglePresenter = useCallback(
    (presenterId: string) => {
      const current = snapshot.presenters.find((p) => p.id === presenterId)?.picked ?? false;
      if (remote) {
        void write(() => setPresenterPickedAction(activeId, presenterId, !current));
        return;
      }
      setState((s) => {
        const mine = { ...(s.picks[activeId] ?? {}), [presenterId]: !current };
        return { ...s, picks: { ...s.picks, [activeId]: mine } };
      });
    },
    [activeId, snapshot.presenters, remote, write],
  );

  const startMaking = useCallback(async () => {
    setBusy(true);
    setActionError(null);
    try {
      const res = await startMakingAction(activeId);
      if (!res.ok) {
        setActionError(res.error);
        return { ok: false as const, error: res.error };
      }
      return { ok: true as const, alreadyQueued: res.value.alreadyQueued };
    } catch {
      const error = "Could not reach the server. Try again.";
      setActionError(error);
      return { ok: false as const, error };
    } finally {
      setBusy(false);
    }
  }, [activeId]);

  const openDepartment = useCallback((id: DepartmentId) => {
    if (!DEPARTMENT_IDS.includes(id)) return;
    setOpenDept(id);
    if (window.location.hash !== `#dept=${id}`) window.history.replaceState(null, "", `#dept=${id}`);
  }, []);
  const closeDepartment = useCallback(() => {
    setOpenDept(null);
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }, []);

  // Programmatic control (Tour mode adds window.hookyard.tour itself).
  useEffect(() => {
    window.hookyard = { ...(window.hookyard ?? {}), openDepartment, closeDepartment, departments: [...DEPARTMENT_IDS] };
  }, [openDepartment, closeDepartment]);
  const openVideo = useCallback((v: VideoTile) => setVideo(v), []);
  const closeVideo = useCallback(() => setVideo(null), []);

  const value: Store = {
    provider: boot.provider,
    isDemo: boot.provider === "demo",
    remote,
    access: boot.access,
    hasProfiles,
    busy,
    actionError,
    saveSettings,
    settings: state.settings,
    updateSettings,
    resetSettings,
    profiles,
    activeId,
    setActiveId,
    addProfile,
    snapshot,
    rawSnapshot,
    decisions,
    decide,
    togglePresenter,
    scope,
    setScope,
    startMaking,
    openDept,
    openDepartment,
    closeDepartment,
    optimistic,
    dismissFailed,
    system: boot.system,
    tourActive,
    setTourActive,
    video,
    openVideo,
    closeVideo,
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useStore(): Store {
  const s = useContext(Ctx);
  if (!s) throw new Error("useStore must be used inside StoreProvider");
  return s;
}
