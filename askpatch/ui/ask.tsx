// The Ask tab for the Chiron UI, from chiron-mcp's askpatch. Save it as src/ask.tsx and wrap
// the settings in src/overrideConfig.tsx with withAsk(...). Built with VITE_ASK_URL=/ask the
// UI has an Ask tab; built without it, the UI is exactly as before.
import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Home as HomeIcon,
  Search as SearchIcon,
  TableChart as TableChartIcon,
  FileCopy as FileCopyIcon,
  Addchart as AddChartIcon,
  QuestionAnswer as AskIcon,
} from "@mui/icons-material";
import { useParams } from "react-router-dom";

const ASK_URL = (import.meta.env.VITE_ASK_URL || "").replace(/\/$/, "");
const MIN_HEIGHT = 480;

// A bar the page keeps over the bottom of the window at this point (Chiron's footer is
// one, and a site may add a banner): fixed or sticky, at least half the window wide but
// under a third of its height (not a layer over the whole page), and not one that holds
// the Ask frame itself.
function barAt(frame: HTMLElement, y: number): HTMLElement | null {
  if (y < 0) return null;
  for (const hit of document.elementsFromPoint(window.innerWidth / 2, y)) {
    if (hit === frame || hit.contains(frame)) continue;
    for (let el: HTMLElement | null = hit as HTMLElement; el && el !== document.body; el = el.parentElement) {
      if (el.contains(frame)) break;
      const position = getComputedStyle(el).position;
      const box = el.getBoundingClientRect();
      if ((position === "fixed" || position === "sticky") && box.width >= window.innerWidth / 2
          && box.height < window.innerHeight / 3)
        return el;
    }
  }
  return null;
}

// The Ask frame's height: from its top to the bottom of the window, above any bars fixed
// there (one above the other, a few at most), so the message box is never under a footer
// however tall the site's header and footer are.
function fitHeight(frame: HTMLElement): number {
  const top = frame.getBoundingClientRect().top + window.scrollY;
  let bottom = window.innerHeight;
  for (let i = 0; i < 4; i++) {
    const bar = barAt(frame, bottom - 1);
    if (!bar) break;
    bottom = bar.getBoundingClientRect().top;
  }
  return Math.max(MIN_HEIGHT, Math.floor(bottom - top - 8));
}

// The Ask page for the dataset being viewed, inside Chiron's page
function AskRoute() {
  const { dataset_id } = useParams();
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState<number>();

  useEffect(() => {
    const el = frame.current;
    if (!el) return;
    let raf = 0;
    const fit = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const next = fitHeight(el);
        setHeight((now) => (now !== undefined && Math.abs(now - next) < 2 ? now : next));
      });
    };
    fit();
    // a banner, a font or the dataset's header can arrive after the first layout
    const late = window.setTimeout(fit, 600);
    window.addEventListener("resize", fit);
    const watch = new ResizeObserver(fit);
    watch.observe(document.body);

    // Chiron signs people out after an hour without a key or a click on its own page, and
    // what happens in the Ask frame doesn't reach it. Ask's page says when someone is
    // working in it; this turns that into an event Chiron's idle timer counts. (When Ask
    // is on Chiron's own address, Ask's page does that itself.)
    const onMessage = (e: MessageEvent) => {
      if (e.source === el.contentWindow && e.data?.type === "chiron-ask-activity")
        document.dispatchEvent(new Event("MSPointerDown"));
    };
    window.addEventListener("message", onMessage);

    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(late);
      window.removeEventListener("resize", fit);
      watch.disconnect();
      window.removeEventListener("message", onMessage);
    };
  }, []);

  return (
    <iframe
      ref={frame}
      title="Ask"
      // the copy buttons in Ask write to the clipboard from inside this frame
      allow="clipboard-write"
      src={`${ASK_URL}/?dataset=${encodeURIComponent(dataset_id ?? "")}`}
      style={{
        width: "100%",
        height: height ? `${height}px` : "calc(100vh - 112px)",
        minHeight: MIN_HEIGHT,
        border: 0,
        display: "block",
      }}
    />
  );
}

type Tab = { label: string; link: string; icon: ReactNode };
type Settings = { routes?: { datasetMore?: unknown[] }; header?: { nav?: Tab[] } };

// Chiron's own tabs: the UI replaces a list of tabs whole, so adding one lists the others
const CHIRON_TABS: Tab[] = [
  { label: "Dataset Home", link: "/dataset", icon: <HomeIcon /> },
  { label: "Query", link: "/query", icon: <SearchIcon /> },
  { label: "Results", link: "/results", icon: <TableChartIcon /> },
  { label: "Reports", link: "/reports", icon: <FileCopyIcon /> },
  { label: "Aggregate", link: "/aggregate", icon: <AddChartIcon /> },
];

export function withAsk<T extends object>(settings: T): T {
  if (!ASK_URL) return settings;
  const { routes = {}, header = {} } = settings as Settings;
  return {
    ...settings,
    routes: { ...routes, datasetMore: [...(routes.datasetMore ?? []), { path: "ask", element: <AskRoute /> }] },
    header: { ...header, nav: [...(header.nav ?? CHIRON_TABS), { label: "Ask", link: "/ask", icon: <AskIcon /> }] },
  } as T;
}
