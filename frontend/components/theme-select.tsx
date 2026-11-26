import { useEffect, useRef, useState } from "react";

type Theme = "system" | "light" | "dark";
const storageKey = "investment-journal-theme";
const isTheme = (value: unknown): value is Theme =>
  value === "system" || value === "light" || value === "dark";
const options: ReadonlyArray<{ value: Theme; label: string }> = [
  { value: "system", label: "跟随系统" },
  { value: "light", label: "浅色模式" },
  { value: "dark", label: "深色模式" },
];

function readTheme(): Theme {
  try {
    const value = localStorage.getItem(storageKey);
    return isTheme(value) ? value : "system";
  } catch {
    return "system";
  }
}

export function ThemeSelect() {
  const [theme, setTheme] = useState<Theme>(readTheme);
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        theme === "system" ? (media.matches ? "dark" : "light") : theme;
    };
    const sync = (event: StorageEvent) => {
      if (event.key === storageKey || event.key === null) setTheme(readTheme());
    };
    apply();
    media.addEventListener("change", apply);
    window.addEventListener("storage", sync);
    return () => {
      media.removeEventListener("change", apply);
      window.removeEventListener("storage", sync);
    };
  }, [theme]);

  useEffect(() => {
    if (!open) return;
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", closeOnOutsideClick);
    return () => document.removeEventListener("pointerdown", closeOnOutsideClick);
  }, [open]);

  const selectTheme = (value: Theme) => {
    setTheme(value);
    setOpen(false);
    triggerRef.current?.focus();
    try { localStorage.setItem(storageKey, value); } catch { /* Still apply for this session. */ }
  };

  return (
    <div
      ref={containerRef}
      className={`multi-filter theme-select ${open ? "open" : ""}`}
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          setOpen(false);
          triggerRef.current?.focus();
        }
      }}
    >
      <button
        ref={triggerRef}
        className="multi-filter-trigger"
        type="button"
        aria-label="外观主题"
        aria-expanded={open}
        aria-controls="theme-select-menu"
        onClick={() => setOpen((current) => !current)}
      >
        <strong>{options.find((option) => option.value === theme)?.label}</strong>
      </button>
      {open && (
        <div className="multi-filter-menu" id="theme-select-menu" role="group" aria-label="外观主题选项">
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              className={theme === option.value ? "active" : ""}
              aria-pressed={theme === option.value}
              onClick={() => selectTheme(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
