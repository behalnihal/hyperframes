import { useSyncExternalStore } from "react";
import { usePlayerStore } from "../../player/store/playerStore";
import profiles from "./platformMargins.json";

type Profile = keyof typeof profiles | "Generic" | "Custom";
type Margins = { profile: Profile; inset: number[] };
const generic: Margins = { profile: "Generic", inset: [5, 5, 5, 5] };
const memory = new Map<string, Margins>();
const listeners = new Set<() => void>();
const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};

function read(key: string): Margins {
  const cached = memory.get(key);
  if (cached) return cached;
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "null");
    if (
      saved &&
      ["Generic", "Custom", ...Object.keys(profiles)].includes(saved.profile) &&
      Array.isArray(saved.inset) &&
      saved.inset.length === 4 &&
      saved.inset.every((n: unknown) => typeof n === "number" && n >= 0 && n <= 45)
    ) {
      memory.set(key, saved);
      return saved;
    }
  } catch {
    /* Storage may be unavailable in embedded Studio. */
  }
  return generic;
}

export function usePlatformMargins() {
  const project = usePlayerStore((s) => s.timelineProjectId);
  const key = "hf:platformMargins:" + (project ?? "preview");
  const value = useSyncExternalStore(
    subscribe,
    () => read(key),
    () => generic,
  );
  function update(next: Margins) {
    memory.set(key, next);
    try {
      if (project) localStorage.setItem(key, JSON.stringify(next));
    } catch {
      /* Keep session state */
    }
    listeners.forEach((fn) => fn());
  }
  return { value, update };
}

export function PlatformMargins() {
  const { value, update } = usePlatformMargins();
  return (
    <details className="relative text-xs text-white">
      <summary
        className="cursor-pointer rounded-md bg-black/70 p-1.5"
        aria-label="Platform safe area"
      >
        {value.profile}
      </summary>
      <div className="absolute top-full right-0 mt-1 w-48 rounded-lg bg-black/90 p-3 shadow-xl">
        <select
          aria-label="Platform profile"
          value={value.profile}
          className="w-full rounded bg-black p-1"
          onChange={(e) => {
            const profile = e.target.value as Profile;
            update({
              profile,
              inset:
                profile === "Generic"
                  ? generic.inset
                  : profile === "Custom"
                    ? value.inset
                    : profiles[profile],
            });
          }}
        >
          {["Generic", ...Object.keys(profiles), "Custom"].map((p) => (
            <option key={p}>{p}</option>
          ))}
        </select>
        {["Top", "Right", "Bottom", "Left"].map((side, i) => (
          <label key={side} className="mt-2 flex items-center justify-between">
            {side} %
            <input
              type="number"
              className="w-16 rounded bg-white/15 p-1"
              min={0}
              max={45}
              value={value.inset[i]}
              onChange={(e) => {
                const n = e.target.valueAsNumber;
                if (Number.isFinite(n))
                  update({
                    profile: "Custom",
                    inset: value.inset.map((v, j) => (j === i ? Math.min(45, Math.max(0, n)) : v)),
                  });
              }}
            />
          </label>
        ))}
      </div>
    </details>
  );
}
