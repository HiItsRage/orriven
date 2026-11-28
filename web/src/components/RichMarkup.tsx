import {
  AlertTriangle,
  Check,
  CheckSquare,
  ChevronRight,
  Copy,
  ExternalLink,
  FileCode2,
  Flame,
  Info,
  Lightbulb,
  Square,
} from "lucide-react";
import { Fragment, useState, type CSSProperties, type ReactNode } from "react";

export interface FileLinkTarget {
  path: string;
  startLine?: number;
  endLine?: number;
  label?: string;
}

interface RichMarkupProps {
  content: string;
  onOpenFile?: (target: FileLinkTarget) => void;
  className?: string;
}

const KNOWN_FILE_EXT_RE =
  /\.(?:py|tsx?|jsx?|mjs|cjs|json|toml|ya?ml|md|mdx|css|scss|html|sql|rs|go|java|kt|rb|php|c|cpp|h|hpp|sh|ps1|bat|cmd|txt|env|lock)$/i;

const COLOR_ALIASES: Record<string, string> = {
  teal: "var(--signal-teal)",
  orange: "var(--accent)",
  ember: "var(--accent)",
  sky: "var(--tone-sky)",
  blue: "var(--tone-sky)",
  cyan: "var(--signal-teal)",
  green: "var(--tone-emerald)",
  emerald: "var(--tone-emerald)",
  amber: "var(--tone-amber)",
  yellow: "var(--tone-amber)",
  red: "var(--tone-rose)",
  rose: "var(--tone-rose)",
  violet: "var(--tone-violet)",
  purple: "var(--tone-violet)",
  magenta: "var(--tone-violet)",
  gray: "var(--text-secondary)",
  grey: "var(--text-secondary)",
  muted: "var(--text-muted)",
};

const FONT_LEGACY_SIZES: Record<string, string> = {
  "1": "10.5px",
  "2": "12px",
  "3": "13.5px",
  "4": "15px",
  "5": "17.5px",
  "6": "21px",
  "7": "25px",
};

export function sanitizeColor(raw: string): string | undefined {
  const val = raw.trim().toLowerCase();
  if (!val) return undefined;
  if (COLOR_ALIASES[val]) return COLOR_ALIASES[val];
  if (/^#[0-9a-f]{3,8}$/i.test(val)) return val;
  if (/^rgb\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)$/.test(val)) return val;
  if (/^var\(--[a-z0-9-]+\)$/i.test(val)) return val;
  if (/^[a-z]{3,20}$/.test(val)) return val;
  return undefined;
}

function sanitizeFontSize(raw: string): string | undefined {
  const val = raw.trim().toLowerCase();
  if (FONT_LEGACY_SIZES[val]) return FONT_LEGACY_SIZES[val];
  const m = val.match(/^(\d+(?:\.\d+)?)(px|rem|em|%)$/);
  if (!m) return undefined;
  const num = Number(m[1]);
  const unit = m[2];
  if (unit === "px") return `${Math.min(32, Math.max(10, num))}px`;
  if (unit === "em" || unit === "rem") return `${Math.min(2.2, Math.max(0.75, num))}rem`;
  if (unit === "%") return `${Math.min(200, Math.max(70, num))}%`;
  return undefined;
}

export function parseFileLink(href: string): FileLinkTarget | null {
  const trimmed = href.trim();
  if (!trimmed || /^(?:https?:|mailto:|javascript:|data:|vbscript:)/i.test(trimmed)) {
    return null;
  }
  const clean = trimmed.replace(/^@/, "");
  const fragMatch = clean.match(/^(.*?)(?:#L(\d+)(?:-L?(\d+))?|:(\d+)(?::\d+)?)$/);
  const basePath = (fragMatch ? fragMatch[1] : clean).trim();
  const sLine = fragMatch?.[2] || fragMatch?.[4];
  const eLine = fragMatch?.[3];
  const looksLikeFile =
    basePath.toLowerCase().startsWith("file://") ||
    basePath.includes("/") ||
    basePath.includes("\\") ||
    KNOWN_FILE_EXT_RE.test(basePath);
  if (!looksLikeFile) return null;
  return {
    path: basePath,
    startLine: sLine ? Number(sLine) : undefined,
    endLine: eLine ? Number(eLine) : sLine ? Number(sLine) : undefined,
  };
}

function parseStyleAttributes(tagName: string, attrsRaw: string): CSSProperties {
  const style: CSSProperties = {};
  const low = tagName.toLowerCase();
  if (low === "small") style.fontSize = "11.5px";
  if (low === "big") style.fontSize = "16px";
  if (low === "u") style.textDecoration = "underline";

  const colorAttr = attrsRaw.match(/\bcolor\s*=\s*["']([^"']+)["']/i)?.[1];
  if (colorAttr) {
    const c = sanitizeColor(colorAttr);
    if (c) style.color = c;
  }
  const sizeAttr = attrsRaw.match(/\bsize\s*=\s*["']?([1-7])["']?/i)?.[1];
  if (sizeAttr && FONT_LEGACY_SIZES[sizeAttr]) {
    style.fontSize = FONT_LEGACY_SIZES[sizeAttr];
  }

  const styleAttr = attrsRaw.match(/\bstyle\s*=\s*["']([^"']+)["']/i)?.[1];
  if (styleAttr) {
    for (const decl of styleAttr.split(";")) {
      const colon = decl.indexOf(":");
      if (colon <= 0) continue;
      const prop = decl.slice(0, colon).trim().toLowerCase();
      const val = decl.slice(colon + 1).trim();
      if (prop === "color") {
        const c = sanitizeColor(val);
        if (c) style.color = c;
      } else if (prop === "background-color" || prop === "background") {
        const bg = sanitizeColor(val);
        if (bg) {
          style.backgroundColor = bg;
          style.padding = "0 4px";
          style.borderRadius = "4px";
        }
      } else if (prop === "font-size") {
        const fs = sanitizeFontSize(val);
        if (fs) style.fontSize = fs;
      } else if (prop === "font-weight") {
        if (/^(?:bold|[6-9]00)$/i.test(val)) style.fontWeight = 600;
      } else if (prop === "font-style" && val.toLowerCase() === "italic") {
        style.fontStyle = "italic";
      } else if (prop === "text-decoration" && /underline|line-through/i.test(val)) {
        style.textDecoration = val.toLowerCase();
      }
    }
  }
  return style;
}

function richTagToCss(spec: string): CSSProperties {
  const style: CSSProperties = {};
  for (const part of spec.trim().split(/\s+/)) {
    const low = part.toLowerCase();
    if (low === "bold") style.fontWeight = 600;
    else if (low === "italic") style.fontStyle = "italic";
    else if (low === "underline") style.textDecoration = "underline";
    else if (low === "strike") style.textDecoration = "line-through";
    else if (low === "dim") style.opacity = 0.72;
    else {
      const c = sanitizeColor(low);
      if (c) style.color = c;
    }
  }
  return style;
}

function FileChip({
  target,
  label,
  onOpenFile,
}: {
  target: FileLinkTarget;
  label: string;
  onOpenFile?: (t: FileLinkTarget) => void;
}) {
  const lineSuffix =
    target.startLine !== undefined
      ? target.endLine && target.endLine !== target.startLine
        ? `:${target.startLine}-${target.endLine}`
        : `:${target.startLine}`
      : "";

  return (
    <button
      type="button"
      data-role="file-link"
      title={`Inspect ${target.path}${lineSuffix}`}
      onClick={() => onOpenFile?.({ ...target, label })}
      className="mono inline-flex items-baseline gap-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/80 px-1.5 py-0.25 text-[11.5px] font-medium text-[var(--tone-sky)] transition-colors hover:border-[var(--tone-sky)]/60 hover:bg-[var(--bg-hover)]"
    >
      <FileCode2 className="h-3 w-3 shrink-0 self-center" />
      <span className="underline decoration-[var(--tone-sky)]/40 underline-offset-2">
        {label}
      </span>
      {lineSuffix && (
        <span className="text-[10.5px] text-[var(--text-muted)]">{lineSuffix}</span>
      )}
    </button>
  );
}

const INLINE_PATTERN = new RegExp(
  [
    "!\\[(?<imgAlt>[^\\]]*)\\]\\((?<imgSrc>[^)\\s]+)\\)",
    "\\[(?<mdLabel>[^\\]]+)\\]\\((?<mdHref>[^)\\s]+)\\)",
    "<a\\s+[^>]*href=[\"'](?<aHref>[^\"']+)[\"'][^>]*>(?<aBody>[\\s\\S]*?)<\\/a>",
    "<(?<htmlTag>span|font|mark|u|small|big|strong|b|em|i|del|s|kbd|sub|sup)\\b(?<htmlAttrs>[^>]*)>(?<htmlInner>[\\s\\S]*?)<\\/\\k<htmlTag>>",
    "\\[(?<richSpec>(?:(?:bold|italic|underline|strike|dim|red|green|blue|cyan|magenta|yellow|white|orange|amber|teal|emerald|sky|violet|rose|#[0-9a-fA-F]{3,6})(?:\\s+|(?=\\])))+)\\](?<richInner>[\\s\\S]*?)\\[\\/(?:[^\\]]*)\\]",
    "`(?<codeText>[^`\\n]+)`",
    "\\*\\*\\*(?<boldItalicText>[^\\n*]+?)\\*\\*\\*",
    "(?:\\*\\*(?<boldAst>[^\\n]+?)\\*\\*|__(?<boldUnd>[^\\n]+?)__)",
    "(?:(?<!\\*)\\*(?<italicAst>[^\\n*]+?)\\*(?!\\*)|(?<!_)_(?<italicUnd>[^\\n_]+?)_(?!_))",
    "~~(?<strikeText>[^\\n]+?)~~",
    "(?<bareUrl>https?:\\/\\/[^\\s<>)\"]+)",
  ].join("|"),
  "gi"
);

export function renderInlineMarkup(
  text: string,
  onOpenFile?: (target: FileLinkTarget) => void,
  keyPrefix = "in"
): ReactNode[] {
  const nodes: ReactNode[] = [];
  const regex = new RegExp(INLINE_PATTERN.source, "gi");
  let lastIndex = 0;
  let seq = 0;

  for (const match of text.matchAll(regex)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      nodes.push(
        <Fragment key={`${keyPrefix}-t-${seq++}`}>
          {text.slice(lastIndex, idx)}
        </Fragment>
      );
    }

    const g = match.groups ?? {};
    const {
      imgAlt,
      imgSrc,
      mdLabel,
      mdHref,
      aHref,
      aBody,
      htmlTag,
      htmlAttrs,
      htmlInner,
      richSpec,
      richInner,
      codeText,
      boldItalicText,
      boldAst,
      boldUnd,
      italicAst,
      italicUnd,
      strikeText,
      bareUrl,
    } = g;

    if (imgSrc !== undefined) {
      const safeImg =
        /^(?:https?:\/\/|\/api\/)/i.test(imgSrc.trim()) ? imgSrc.trim() : "";
      if (safeImg) {
        nodes.push(
          <img
            key={`${keyPrefix}-img-${seq++}`}
            src={safeImg}
            alt={imgAlt || ""}
            className="my-2 inline-block max-h-64 rounded-lg border border-[var(--border-hairline)]"
          />
        );
      } else {
        nodes.push(
          <span key={`${keyPrefix}-imgt-${seq++}`} className="text-[var(--text-muted)]">
            [{imgAlt || "image"}]
          </span>
        );
      }
    } else if (mdHref !== undefined || aHref !== undefined) {
      const href = (mdHref ?? aHref ?? "").trim();
      const label = mdLabel ?? (aBody ? aBody.replace(/<[^>]+>/g, "") : href);
      const fileRef = parseFileLink(href);
      if (fileRef) {
        nodes.push(
          <FileChip
            key={`${keyPrefix}-fl-${seq++}`}
            target={fileRef}
            label={label}
            onOpenFile={onOpenFile}
          />
        );
      } else if (/^(?:https?:|mailto:|\/)/i.test(href)) {
        nodes.push(
          <a
            key={`${keyPrefix}-a-${seq++}`}
            href={href}
            target={href.startsWith("/") ? undefined : "_blank"}
            rel={href.startsWith("/") ? undefined : "noreferrer"}
            className="inline-flex items-center gap-0.5 text-[var(--signal-teal)] underline decoration-[var(--signal-teal)]/50 underline-offset-2 hover:text-[var(--text-primary)]"
          >
            <span>{label}</span>
            {!href.startsWith("/") && <ExternalLink className="h-2.5 w-2.5" />}
          </a>
        );
      } else {
        nodes.push(<span key={`${keyPrefix}-s-${seq++}`}>{label}</span>);
      }
    } else if (htmlTag !== undefined) {
      const tag = htmlTag.toLowerCase();
      const innerNodes = renderInlineMarkup(
        htmlInner ?? "",
        onOpenFile,
        `${keyPrefix}-h-${seq}`
      );
      const css = parseStyleAttributes(tag, htmlAttrs ?? "");
      if (tag === "strong" || tag === "b") {
        nodes.push(
          <strong key={`${keyPrefix}-b-${seq++}`} className="font-semibold text-[var(--text-primary)]" style={css}>
            {innerNodes}
          </strong>
        );
      } else if (tag === "em" || tag === "i") {
        nodes.push(
          <em key={`${keyPrefix}-i-${seq++}`} className="italic" style={css}>
            {innerNodes}
          </em>
        );
      } else if (tag === "del" || tag === "s") {
        nodes.push(
          <del key={`${keyPrefix}-del-${seq++}`} className="line-through text-[var(--text-muted)]" style={css}>
            {innerNodes}
          </del>
        );
      } else if (tag === "kbd") {
        nodes.push(
          <kbd
            key={`${keyPrefix}-kbd-${seq++}`}
            className="mono rounded border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--text-primary)] shadow-2xs"
          >
            {innerNodes}
          </kbd>
        );
      } else if (tag === "mark") {
        nodes.push(
          <mark
            key={`${keyPrefix}-mk-${seq++}`}
            className="rounded bg-[var(--accent-soft)] px-1 text-[var(--text-primary)]"
            style={css}
          >
            {innerNodes}
          </mark>
        );
      } else if (tag === "sub") {
        nodes.push(<sub key={`${keyPrefix}-sub-${seq++}`}>{innerNodes}</sub>);
      } else if (tag === "sup") {
        nodes.push(<sup key={`${keyPrefix}-sup-${seq++}`}>{innerNodes}</sup>);
      } else {
        nodes.push(
          <span key={`${keyPrefix}-sp-${seq++}`} style={css}>
            {innerNodes}
          </span>
        );
      }
    } else if (richSpec !== undefined) {
      const innerNodes = renderInlineMarkup(
        richInner ?? "",
        onOpenFile,
        `${keyPrefix}-r-${seq}`
      );
      nodes.push(
        <span key={`${keyPrefix}-rc-${seq++}`} style={richTagToCss(richSpec)}>
          {innerNodes}
        </span>
      );
    } else if (codeText !== undefined) {
      const maybeFile =
        !codeText.includes(" ") && parseFileLink(codeText);
      if (maybeFile && onOpenFile) {
        nodes.push(
          <FileChip
            key={`${keyPrefix}-cf-${seq++}`}
            target={maybeFile}
            label={codeText}
            onOpenFile={onOpenFile}
          />
        );
      } else {
        nodes.push(
          <code
            key={`${keyPrefix}-c-${seq++}`}
            className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/90 px-1.5 py-0.25 text-[11.5px] text-[var(--accent)]"
          >
            {codeText}
          </code>
        );
      }
    } else if (boldItalicText !== undefined) {
      nodes.push(
        <strong key={`${keyPrefix}-bi-${seq++}`} className="font-semibold italic text-[var(--text-primary)]">
          {renderInlineMarkup(boldItalicText, onOpenFile, `${keyPrefix}-bis-${seq}`)}
        </strong>
      );
    } else if (boldAst !== undefined || boldUnd !== undefined) {
      const txt = boldAst ?? boldUnd ?? "";
      nodes.push(
        <strong key={`${keyPrefix}-bo-${seq++}`} className="font-semibold text-[var(--text-primary)]">
          {renderInlineMarkup(txt, onOpenFile, `${keyPrefix}-bos-${seq}`)}
        </strong>
      );
    } else if (italicAst !== undefined || italicUnd !== undefined) {
      const txt = italicAst ?? italicUnd ?? "";
      nodes.push(
        <em key={`${keyPrefix}-em-${seq++}`} className="italic">
          {renderInlineMarkup(txt, onOpenFile, `${keyPrefix}-ems-${seq}`)}
        </em>
      );
    } else if (strikeText !== undefined) {
      nodes.push(
        <del key={`${keyPrefix}-st-${seq++}`} className="line-through text-[var(--text-muted)]">
          {renderInlineMarkup(strikeText, onOpenFile, `${keyPrefix}-sts-${seq}`)}
        </del>
      );
    } else if (bareUrl !== undefined) {
      const cleanedUrl = bareUrl.replace(/[.,;!?)]+$/, "");
      const trailing = bareUrl.slice(cleanedUrl.length);
      nodes.push(
        <Fragment key={`${keyPrefix}-u-${seq++}`}>
          <a
            href={cleanedUrl}
            target="_blank"
            rel="noreferrer"
            className="text-[var(--signal-teal)] underline decoration-[var(--signal-teal)]/50 underline-offset-2 hover:text-[var(--text-primary)]"
          >
            {cleanedUrl}
          </a>
          {trailing}
        </Fragment>
      );
    }

    lastIndex = idx + match[0].length;
  }

  if (lastIndex < text.length) {
    nodes.push(
      <Fragment key={`${keyPrefix}-tail`}>{text.slice(lastIndex)}</Fragment>
    );
  }
  return nodes;
}

function CodeBlockPanel({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    void navigator.clipboard?.writeText(code).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    });
  };

  return (
    <div className="my-2 overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
      <div className="flex items-center justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/80 px-3 py-1 text-[10.5px] text-[var(--text-muted)]">
        <span className="mono font-medium text-[var(--signal-teal)]">
          {lang || "code"}
        </span>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10.5px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-[var(--status-ok)]" />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre className="mono overflow-x-auto p-3 text-[11.5px] leading-relaxed text-[var(--text-primary)]">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function parsePipeCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((c) => c.trim());
}

function isTableSeparatorLine(line: string): boolean {
  const t = line.trim();
  if (!t.includes("-")) return false;
  const cells = parsePipeCells(t);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function parseAlignments(sepLine: string): ("left" | "center" | "right")[] {
  return parsePipeCells(sepLine).map((cell) => {
    if (cell.startsWith(":") && cell.endsWith(":")) return "center";
    if (cell.endsWith(":")) return "right";
    return "left";
  });
}

function CalloutBlock({
  kind,
  body,
  onOpenFile,
}: {
  kind: string;
  body: string[];
  onOpenFile?: (target: FileLinkTarget) => void;
}) {
  const upper = kind.toUpperCase();
  const cfg =
    upper === "WARNING"
      ? { color: "var(--tone-amber)", Icon: AlertTriangle, label: "Warning" }
      : upper === "CAUTION"
        ? { color: "var(--tone-rose)", Icon: Flame, label: "Caution" }
        : upper === "TIP"
          ? { color: "var(--signal-teal)", Icon: Lightbulb, label: "Tip" }
          : upper === "IMPORTANT"
            ? { color: "var(--accent)", Icon: Info, label: "Important" }
            : { color: "var(--tone-sky)", Icon: Info, label: "Note" };
  const IconComp = cfg.Icon;

  return (
    <div
      className="my-2 rounded-r-lg border-l-2 bg-[var(--bg-canvas)]/60 px-3 py-2 text-[12.5px]"
      style={{ borderColor: cfg.color }}
    >
      <div
        className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider"
        style={{ color: cfg.color }}
      >
        <IconComp className="h-3.5 w-3.5" />
        <span>{cfg.label}</span>
      </div>
      <div className="space-y-1 text-[var(--text-primary)]">
        {body.map((ln, i) => (
          <p key={i} className="m-0 leading-relaxed">
            {renderInlineMarkup(ln, onOpenFile, `co-${i}`)}
          </p>
        ))}
      </div>
    </div>
  );
}

function DetailsMenuBlock({
  summary,
  body,
  defaultOpen,
  onOpenFile,
}: {
  summary: string;
  body: string;
  defaultOpen?: boolean;
  onOpenFile?: (target: FileLinkTarget) => void;
}) {
  const [open, setOpen] = useState(Boolean(defaultOpen));
  return (
    <div
      data-role="markup-menu"
      className="my-2 overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60"
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-[12.5px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)]/50"
      >
        <ChevronRight
          className={`h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)] transition-transform ${
            open ? "rotate-90" : ""
          }`}
        />
        <span>{renderInlineMarkup(summary, onOpenFile, "det-sum")}</span>
      </button>
      {open && (
        <div className="border-t border-[var(--border-hairline)] px-3 py-2.5 text-[12.5px]">
          <RichMarkup content={body} onOpenFile={onOpenFile} />
        </div>
      )}
    </div>
  );
}

function HtmlTableBlock({
  inner,
  onOpenFile,
}: {
  inner: string;
  onOpenFile?: (target: FileLinkTarget) => void;
}) {
  const rows: { header: boolean; cells: string[] }[] = [];
  for (const trMatch of inner.matchAll(/<tr(?:\s[^>]*)?>([\s\S]*?)<\/tr>/gi)) {
    const trBody = trMatch[1];
    const cells: string[] = [];
    let isHdr = false;
    for (const cellMatch of trBody.matchAll(/<(th|td)(?:\s[^>]*)?>([\s\S]*?)<\/\1>/gi)) {
      if (cellMatch[1].toLowerCase() === "th") isHdr = true;
      cells.push(cellMatch[2].replace(/<br\s*\/?>/gi, " ").trim());
    }
    if (cells.length > 0) rows.push({ header: isHdr, cells });
  }
  if (rows.length === 0) return null;
  const headerIdx = rows.findIndex((r) => r.header);
  const head = headerIdx >= 0 ? rows[headerIdx].cells : rows[0].cells;
  const body = rows.filter((_, i) => i !== (headerIdx >= 0 ? headerIdx : 0));

  return (
    <div className="my-2 overflow-x-auto rounded-lg border border-[var(--border-hairline)]">
      <table className="w-full border-collapse text-left text-[12px]">
        <thead className="border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[11px] font-semibold text-[var(--signal-teal)]">
          <tr>
            {head.map((h, i) => (
              <th key={i} className="px-3 py-2">
                {renderInlineMarkup(h, onOpenFile, `hth-${i}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--border-hairline)]">
          {body.map((r, rIdx) => (
            <tr key={rIdx} className="hover:bg-[var(--bg-hover)]/40">
              {head.map((_, cIdx) => (
                <td key={cIdx} className="px-3 py-1.5 text-[var(--text-primary)]">
                  {renderInlineMarkup(r.cells[cIdx] ?? "", onOpenFile, `htd-${rIdx}-${cIdx}`)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function preprocessBlockHtml(raw: string): string {
  return raw
    .replace(/<h([1-6])(?:\s[^>]*)?>([\s\S]*?)<\/h\1>/gi, (_, lvl, inner) => {
      return `\n${"#".repeat(Number(lvl))} ${inner.trim()}\n`;
    })
    .replace(/<hr\s*\/?>/gi, "\n---\n")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<li(?:\s[^>]*)?>([\s\S]*?)<\/li>/gi, (_, inner) => `- ${inner.trim()}\n`)
    .replace(/<\/?(?:ul|ol|nav|menu|p|div|section|center)[^>]*>/gi, "\n");
}

function RichMarkdownSection({
  text,
  onOpenFile,
}: {
  text: string;
  onOpenFile?: (target: FileLinkTarget) => void;
}) {
  const normalized = preprocessBlockHtml(text);
  const lines = normalized.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let i = 0;
  let k = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    // Fenced code block
    const fence = trimmed.match(/^(```+|~~~+)\s*([a-zA-Z0-9_-]*)/);
    if (fence) {
      const marker = fence[1][0];
      const len = fence[1].length;
      const lang = fence[2] || "";
      const codeLines: string[] = [];
      i++;
      while (i < lines.length) {
        const curTrim = lines[i].trim();
        if (curTrim.startsWith(marker.repeat(len)) && /^`+$|^~+$/.test(curTrim)) {
          i++;
          break;
        }
        codeLines.push(lines[i]);
        i++;
      }
      blocks.push(<CodeBlockPanel key={`cb-${k++}`} lang={lang} code={codeLines.join("\n")} />);
      continue;
    }

    // Headings
    const heading = trimmed.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      const level = heading[1].length;
      const cls =
        level === 1
          ? "mt-3 mb-1.5 border-b border-[var(--border-hairline)] pb-1 text-[17px] font-semibold tracking-tight text-[var(--text-primary)]"
          : level === 2
            ? "mt-2.5 mb-1 border-b border-[var(--border-hairline)] pb-1 text-[15px] font-semibold text-[var(--text-primary)]"
            : level === 3
              ? "mt-2 mb-1 text-[13.5px] font-semibold text-[var(--signal-teal)]"
              : "mt-1.5 mb-0.5 text-[12.5px] font-semibold uppercase tracking-wider text-[var(--accent)]";
      blocks.push(
        <div key={`h-${k++}`} role="heading" aria-level={level} className={cls}>
          {renderInlineMarkup(heading[2], onOpenFile, `hd-${k}`)}
        </div>
      );
      i++;
      continue;
    }

    // Horizontal rule
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<hr key={`hr-${k++}`} className="my-2.5 border-[var(--border-hairline)]" />);
      i++;
      continue;
    }

    // GFM Table
    if (line.includes("|") && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1])) {
      const headers = parsePipeCells(line);
      const aligns = parseAlignments(lines[i + 1]);
      i += 2;
      const bodyRows: string[][] = [];
      while (i < lines.length && lines[i].trim().includes("|") && lines[i].trim() !== "") {
        bodyRows.push(parsePipeCells(lines[i]));
        i++;
      }
      blocks.push(
        <div
          key={`tbl-${k++}`}
          className="my-2 overflow-x-auto rounded-lg border border-[var(--border-hairline)]"
        >
          <table className="w-full border-collapse text-[12px]">
            <thead className="border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[11px] font-semibold text-[var(--signal-teal)]">
              <tr>
                {headers.map((h, ci) => (
                  <th key={ci} style={{ textAlign: aligns[ci] ?? "left" }} className="px-3 py-2">
                    {renderInlineMarkup(h, onOpenFile, `th-${k}-${ci}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-hairline)]">
              {bodyRows.map((row, ri) => (
                <tr key={ri} className="hover:bg-[var(--bg-hover)]/45">
                  {headers.map((_, ci) => (
                    <td
                      key={ci}
                      style={{ textAlign: aligns[ci] ?? "left" }}
                      className="px-3 py-1.5 text-[var(--text-primary)]"
                    >
                      {renderInlineMarkup(row[ci] ?? "", onOpenFile, `td-${k}-${ri}-${ci}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // Blockquote / Callout
    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      const calloutMatch = quoteLines[0]?.match(
        /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$/i
      );
      if (calloutMatch) {
        const rest = calloutMatch[2]
          ? [calloutMatch[2], ...quoteLines.slice(1)]
          : quoteLines.slice(1);
        blocks.push(
          <CalloutBlock
            key={`co-${k++}`}
            kind={calloutMatch[1]}
            body={rest}
            onOpenFile={onOpenFile}
          />
        );
      } else {
        blocks.push(
          <blockquote
            key={`bq-${k++}`}
            className="my-1.5 border-l-2 border-[var(--accent)]/60 pl-3 text-[12.5px] italic text-[var(--text-secondary)]"
          >
            {quoteLines.map((ql, qi) => (
              <p key={qi} className="m-0 leading-relaxed">
                {renderInlineMarkup(ql, onOpenFile, `bqi-${k}-${qi}`)}
              </p>
            ))}
          </blockquote>
        );
      }
      continue;
    }

    // Lists (unordered / ordered / checklist)
    const listMatch = line.match(/^(\s*)(?:([-*+])|(\d+)\.)\s+(.*)$/);
    if (listMatch) {
      const isOrdered = Boolean(listMatch[3]);
      const items: { indent: number; checked: boolean | null; text: string }[] = [];
      while (i < lines.length) {
        const m = lines[i].match(/^(\s*)(?:([-*+])|(\d+)\.)\s+(.*)$/);
        if (!m || Boolean(m[3]) !== isOrdered) break;
        const indent = Math.min(3, Math.floor(m[1].length / 2));
        const bodyRaw = m[4];
        const task = bodyRaw.match(/^\[(x|X| )\]\s+(.*)$/);
        items.push({
          indent,
          checked: task ? task[1].toLowerCase() === "x" : null,
          text: task ? task[2] : bodyRaw,
        });
        i++;
      }
      const ListTag = isOrdered ? "ol" : "ul";
      blocks.push(
        <ListTag
          key={`list-${k++}`}
          className={`my-1.5 space-y-1 pl-5 text-[13px] ${
            items.some((x) => x.checked !== null)
              ? "list-none pl-1"
              : isOrdered
                ? "list-decimal marker:text-[var(--accent)]"
                : "list-disc marker:text-[var(--signal-teal)]"
          }`}
        >
          {items.map((item, li) => (
            <li
              key={li}
              style={{ marginLeft: `${item.indent * 14}px` }}
              className="leading-relaxed"
            >
              {item.checked !== null && (
                <span className="mr-1.5 inline-flex align-text-bottom">
                  {item.checked ? (
                    <CheckSquare className="h-3.5 w-3.5 text-[var(--status-ok)]" />
                  ) : (
                    <Square className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                  )}
                </span>
              )}
              <span>{renderInlineMarkup(item.text, onOpenFile, `li-${k}-${li}`)}</span>
            </li>
          ))}
        </ListTag>
      );
      continue;
    }

    // Paragraph (coalesce contiguous plain text lines cleanly)
    const paraLines: string[] = [];
    while (i < lines.length) {
      const cur = lines[i];
      const curTrim = cur.trim();
      if (
        !curTrim ||
        /^(```+|~~~+)/.test(curTrim) ||
        /^#{1,6}\s+/.test(curTrim) ||
        /^(?:-{3,}|\*{3,}|_{3,})$/.test(curTrim) ||
        curTrim.startsWith(">") ||
        /^(\s*)(?:([-*+])|(\d+)\.)\s+/.test(cur) ||
        (cur.includes("|") && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1]))
      ) {
        break;
      }
      paraLines.push(cur);
      i++;
    }
    blocks.push(
      <p key={`p-${k++}`} className="my-1 whitespace-pre-wrap leading-relaxed text-[var(--text-primary)]">
        {renderInlineMarkup(paraLines.join("\n"), onOpenFile, `p-${k}`)}
      </p>
    );
  }

  return <>{blocks}</>;
}

export function RichMarkup({ content, onOpenFile, className }: RichMarkupProps) {
  if (!content) return null;

  const specialRe =
    /<details(\s[^>]*)?>\s*<summary>([\s\S]*?)<\/summary>([\s\S]*?)<\/details>|<table(?:\s[^>]*)?>([\s\S]*?)<\/table>/gi;
  const parts: ReactNode[] = [];
  let pos = 0;
  let seq = 0;

  for (const match of content.matchAll(specialRe)) {
    const idx = match.index ?? 0;
    if (idx > pos) {
      parts.push(
        <RichMarkdownSection
          key={`sec-${seq++}`}
          text={content.slice(pos, idx)}
          onOpenFile={onOpenFile}
        />
      );
    }
    if (match[2] !== undefined) {
      parts.push(
        <DetailsMenuBlock
          key={`det-${seq++}`}
          summary={match[2].trim()}
          body={match[3].trim()}
          defaultOpen={/\bopen\b/i.test(match[1] ?? "")}
          onOpenFile={onOpenFile}
        />
      );
    } else if (match[4] !== undefined) {
      parts.push(
        <HtmlTableBlock key={`htbl-${seq++}`} inner={match[4]} onOpenFile={onOpenFile} />
      );
    }
    pos = idx + match[0].length;
  }

  if (pos < content.length) {
    parts.push(
      <RichMarkdownSection
        key={`sec-${seq}`}
        text={content.slice(pos)}
        onOpenFile={onOpenFile}
      />
    );
  }

  return <div className={className ?? "space-y-1 text-[13px]"}>{parts}</div>;
}
