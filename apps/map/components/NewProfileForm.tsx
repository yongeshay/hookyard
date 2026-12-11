"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useStore } from "./store";
import { Header } from "./Header";

export function NewProfileForm() {
  const { addProfile, isDemo, remote, access, busy, actionError } = useStore();
  const router = useRouter();
  const [name, setName] = useState("");
  const [product, setProduct] = useState("");
  const [brief, setBrief] = useState("");
  const [productUrl, setProductUrl] = useState("");
  const [voiceNotes, setVoiceNotes] = useState("");
  const [claims, setClaims] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      setError("Give the brand a name.");
      return;
    }
    if (productUrl.trim() && !/^https?:\/\//i.test(productUrl.trim())) {
      setError("The product page URL should start with https://");
      return;
    }
    setError(null);
    const res = await addProfile({
      name,
      product,
      brief,
      productUrl,
      voiceNotes,
      allowedClaims: claims.split("\n"),
    });
    if (!res.ok) {
      setError(res.error);
      return;
    }
    router.push("/");
  }

  return (
    <>
      <Header />
      <main className="page-narrow" id="main">
        <p className="eyebrow">Brand profiles</p>
        <h1>New profile</h1>
        <p className="note">
          A profile gives one brand its own trends, scripts, presenters, videos, numbers and approvals.
          {isDemo ? " Demo mode: the profile is saved in this browser only." : ""}
          {remote ? " The profile and its brand kit are saved to the database." : ""}
        </p>
        {!access.canWrite && (
          <p className="notice" role="note">
            Read-only. No owner passcode is set, so profiles cannot be created here.
          </p>
        )}
        <form className="form" onSubmit={submit} noValidate>
          <div className="field">
            <label htmlFor="pf-name">Brand name</label>
            <input id="pf-name" value={name} onChange={(e) => setName(e.target.value)} required autoComplete="off" />
          </div>
          <div className="field">
            <label htmlFor="pf-product">Product</label>
            <input id="pf-product" value={product} onChange={(e) => setProduct(e.target.value)} autoComplete="off" />
          </div>
          <div className="field">
            <label htmlFor="pf-brief">Brief</label>
            <textarea
              id="pf-brief"
              rows={4}
              value={brief}
              onChange={(e) => setBrief(e.target.value)}
              placeholder="What the product is, who it is for, what the videos should show."
            />
          </div>
          <div className="field">
            <label htmlFor="pf-url">Product page URL</label>
            <input
              id="pf-url"
              type="url"
              inputMode="url"
              value={productUrl}
              onChange={(e) => setProductUrl(e.target.value)}
              placeholder="https://"
            />
          </div>
          <div className="field">
            <label htmlFor="pf-voice">Brand voice notes</label>
            <textarea id="pf-voice" rows={3} value={voiceNotes} onChange={(e) => setVoiceNotes(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="pf-claims">Allowed claims</label>
            <textarea
              id="pf-claims"
              rows={4}
              value={claims}
              onChange={(e) => setClaims(e.target.value)}
              aria-describedby="pf-claims-help"
            />
            <p id="pf-claims-help" className="help">
              One per line. The Claims checker blocks any product claim that is not on this list.
            </p>
          </div>
          <fieldset className="field uploads">
            <legend>Uploads</legend>
            <p className="help">
              Past ads, reviews, logo and video library. Uploads arrive with the storage milestone; nothing is uploaded
              yet.
            </p>
            <input type="file" disabled aria-label="Uploads (not available yet)" />
          </fieldset>
          {(error ?? actionError) && (
            <p className="form-error" role="alert">
              {error ?? actionError}
            </p>
          )}
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={!access.canWrite || busy}>
              {busy ? "Saving..." : "Create profile"}
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => router.push("/")}>
              Cancel
            </button>
          </div>
        </form>
      </main>
    </>
  );
}
