import { Check, ChevronDown, Search } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

export interface SelectOption {
  value: string;
  label: string;
  description?: string;
  dotColor?: string;
  icon?: ReactNode;
}

interface SelectMenuProps {
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  ariaLabel: string;
  placeholder?: string;
  disabled?: boolean;
  placement?: "bottom" | "top";
  align?: "left" | "right";
  prefixIcon?: ReactNode;
  triggerClassName?: string;
  menuWidthClass?: string;
  searchable?: boolean;
  searchPlaceholder?: string;
  emptyLabel?: string;
  allowCustomValue?: boolean;
  footerSlot?: ReactNode;
}

export function SelectMenu({
  value,
  options,
  onChange,
  ariaLabel,
  placeholder = "Select...",
  disabled = false,
  placement = "bottom",
  align = "left",
  prefixIcon,
  triggerClassName = "",
  menuWidthClass = "min-w-[210px]",
  searchable,
  searchPlaceholder = "Filter options...",
  emptyLabel = "No options available",
  allowCustomValue = false,
  footerSlot,
}: SelectMenuProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const selected = options.find((opt) => opt.value === value);
  const showSearch = searchable ?? options.length >= 10;

  const filteredOptions = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!showSearch || !q) return options;
    return options.filter(
      (opt) =>
        opt.label.toLowerCase().includes(q) ||
        opt.value.toLowerCase().includes(q) ||
        (opt.description?.toLowerCase().includes(q) ?? false)
    );
  }, [options, query, showSearch]);

  useEffect(() => {
    if (!open) {
      setQuery("");
      return;
    }
    if (showSearch) {
      const id = window.requestAnimationFrame(() => searchRef.current?.focus());
      return () => window.cancelAnimationFrame(id);
    }
  }, [open, showSearch]);

  useEffect(() => {
    if (!open) return;
    const handleOutside = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleEsc);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleEsc);
    };
  }, [open]);

  const positionClass =
    placement === "top" ? "bottom-full mb-1.5" : "top-full mt-1.5";
  const alignClass = align === "right" ? "right-0" : "left-0";
  const isFullWidth = triggerClassName.split(/\s+/).includes("w-full");

  return (
    <div
      ref={rootRef}
      className={`relative ${isFullWidth ? "block w-full" : "inline-block"}`}
    >
      <button
        type="button"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        className={`orr-btn-secondary ${
          /\bh-\d/.test(triggerClassName) ? "" : "h-8"
        } min-w-0 max-w-full justify-between overflow-hidden px-3 text-[12px] ${
          open
            ? "border-[var(--accent-border)] bg-[var(--bg-hover)] text-[var(--text-primary)]"
            : ""
        } ${triggerClassName}`}
      >
        <span className="flex min-w-0 flex-1 items-center gap-2 text-left">
          {prefixIcon && (
            <span className="shrink-0 text-[var(--text-muted)]">
              {prefixIcon}
            </span>
          )}
          {selected?.dotColor && (
            <span
              className="h-1.5 w-1.5 shrink-0 rounded-full"
              style={{ backgroundColor: selected.dotColor }}
            />
          )}
          {selected?.icon && (
            <span className="shrink-0 text-[var(--text-secondary)]">
              {selected.icon}
            </span>
          )}
          <span className="truncate text-[var(--text-primary)]">
            {selected?.label ?? (value ? value : placeholder)}
          </span>
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
            open ? "rotate-180" : ""
          }`}
        />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            role="listbox"
            aria-label={ariaLabel}
            initial={{ opacity: 0.92, y: placement === "top" ? 4 : -4, scale: 0.99 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: placement === "top" ? 3 : -3, scale: 0.99 }}
            transition={{ duration: 0.08, ease: "easeOut" }}
            style={{
              boxShadow: "var(--shadow-popover)",
              backgroundColor: "var(--bg-popover)",
            }}
            className={`absolute z-50 ${positionClass} ${alignClass} ${isFullWidth ? "" : "max-w-[340px]"} ${menuWidthClass} overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-popover)]`}
          >
            {showSearch && (
              <div className="border-b border-[var(--border-hairline)] p-1.5">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    ref={searchRef}
                    type="text"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (
                        e.key === "Enter" &&
                        allowCustomValue &&
                        query.trim() &&
                        filteredOptions.length === 0
                      ) {
                        e.preventDefault();
                        onChange(query.trim());
                        setOpen(false);
                      }
                    }}
                    placeholder={searchPlaceholder}
                    className="orr-input h-8 w-full pl-8 pr-2.5 text-[12px]"
                  />
                </div>
              </div>
            )}
            <div className="max-h-64 overflow-y-auto p-1">
              {filteredOptions.length === 0 ? (
                <div className="px-3 py-2 text-[12px] text-[var(--text-muted)]">
                  {allowCustomValue && query.trim()
                    ? "No matching model — use custom value below"
                    : emptyLabel}
                </div>
              ) : (
                filteredOptions.map((opt) => {
                  const isSelected = opt.value === value;
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      onClick={() => {
                        onChange(opt.value);
                        setOpen(false);
                      }}
                      className={`flex w-full items-start justify-between gap-2 rounded-lg px-2.5 py-2 text-left transition-colors ${
                        isSelected
                          ? "bg-[var(--accent-soft)] text-[var(--text-primary)]"
                          : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <div className="flex min-w-0 items-start gap-2">
                        {opt.dotColor && (
                          <span
                            className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full"
                            style={{ backgroundColor: opt.dotColor }}
                          />
                        )}
                        {opt.icon && (
                          <span className="mt-0.5 shrink-0 text-[var(--text-secondary)]">
                            {opt.icon}
                          </span>
                        )}
                        <div className="min-w-0">
                          <div className="truncate text-[12px] font-medium text-[var(--text-primary)]">
                            {opt.label}
                          </div>
                          {opt.description && (
                            <div className="mt-0.5 text-[11px] leading-snug text-[var(--text-muted)]">
                              {opt.description}
                            </div>
                          )}
                        </div>
                      </div>
                      {isSelected && (
                        <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                      )}
                    </button>
                  );
                })
              )}
            </div>
            {allowCustomValue &&
              query.trim().length > 0 &&
              !options.some((opt) => opt.value === query.trim()) && (
                <div className="border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] p-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      onChange(query.trim());
                      setOpen(false);
                    }}
                    className="mono flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[11.5px] text-[var(--accent)] hover:bg-[var(--accent-soft)]"
                  >
                    <span className="truncate">Use &ldquo;{query.trim()}&rdquo;</span>
                    <span className="shrink-0 text-[10px] uppercase tracking-wider opacity-80">
                      Custom
                    </span>
                  </button>
                </div>
              )}
            {footerSlot && (
              <div className="border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] p-2">
                {footerSlot}
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
