/** Hookyard's own mark (blue tile with a hooked corner and the amber "waiting for you" dot), drawn for ImageResponse. */
export function MarkImage({ size, maskable = false }: { size: number; maskable?: boolean }) {
  // Maskable icons keep the mark inside the central 80% safe zone.
  const tile = Math.round(size * (maskable ? 0.62 : 0.8));
  const r = Math.round(tile * 0.29);
  const dot = Math.round(tile * 0.3);
  return (
    <div
      style={{
        width: size,
        height: size,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        background: maskable ? "#eef1f5" : "transparent",
      }}
    >
      <div style={{ position: "relative", display: "flex", width: tile, height: tile }}>
        <div
          style={{
            width: tile,
            height: tile,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            background: "#1f4fe0",
            borderRadius: `${r}px ${r}px ${r}px ${Math.round(r * 0.3)}px`,
            color: "#ffffff",
            fontSize: Math.round(tile * 0.58),
            fontWeight: 700,
          }}
        >
          H
        </div>
        <div
          style={{
            position: "absolute",
            right: -Math.round(dot * 0.3),
            bottom: -Math.round(dot * 0.3),
            width: dot,
            height: dot,
            borderRadius: dot,
            background: "#b25a00",
            border: `${Math.max(2, Math.round(dot * 0.16))}px solid #eef1f5`,
          }}
        />
      </div>
    </div>
  );
}
