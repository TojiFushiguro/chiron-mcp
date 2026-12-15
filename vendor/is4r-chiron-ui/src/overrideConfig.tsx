// For local development, uncomment the apiBaseUrl setting

import {
  Home as HomeIcon,
  Search as SearchIcon,
  TableChart as TableChartIcon,
  FileCopy as FileCopyIcon,
  Addchart as AddChartIcon,
  QuestionAnswer as AskIcon,
} from "@mui/icons-material";
import { useParams } from "react-router-dom";

// Where the "Ask Chiron" server (chiron-mcp) is served from, set when the UI is built:
//   VITE_ASK_URL=/ask                    a web server serves it on this same address,
//                                        which is what lets it read the Chiron login
//                                        (deploy/Dockerfile.web, askpatch/)
//   VITE_ASK_URL=http://localhost:8900   local development, straight at the server
//                                        (scripts/run_all.sh sets it)
// Unset, there is no Ask tab and nothing else changes.
const ASK_URL = (import.meta.env.VITE_ASK_URL || "").replace(/\/$/, "");

// The path prefix the site is served under ("" at the root, "/chiron" under /chiron),
// from vite.config.ts `base`. Chiron's own pages and API live under it too.
const BASE = import.meta.env.BASE_URL.replace(/\/$/, "");

/**
 * Natural-language question box for the current dataset.
 *
 * Rendered as an iframe so the chat, its markdown rendering and its charts live in
 * the Ask Chiron server, and this file stays a small mergeable override rather than
 * a fork of the UI.
 */
function AskRoute() {
  const { dataset_id } = useParams();
  return (
    <iframe
      title="Ask Chiron"
      // The Ask page's "Copy JSON" writes to the clipboard from inside this frame.
      allow="clipboard-write"
      src={`${ASK_URL}/?dataset=${encodeURIComponent(dataset_id ?? "")}`}
      style={{
        width: "100%",
        // Chiron's header is 64px, its footer 40px, and the route container adds an
        // 8px bottom margin. Subtracting all three lands the composer just above the
        // footer with no page scrollbar; the old 160px left a visible gap.
        height: "calc(100vh - 112px)",
        minHeight: 480,
        border: 0,
        display: "block",
      }}
    />
  );
}

// deepMerge replaces arrays wholesale (lib/utils.ts isObject excludes arrays), so
// the nav has to be restated in full, not just appended to.
export const overrideConfig = {
  // Local development against a separate Chiron: apiBaseUrl: "http://localhost:8000".
  // Otherwise the API is on this origin, under the same path prefix as the UI.
  apiBaseUrl: BASE,
  routes: {
    datasetMore: ASK_URL ? [{ path: "ask", element: <AskRoute /> }] : [],
  },
  header: {
    // Chiron's default is "/login/", which Django does not serve; the real form is
    // at /accounts/login/. Without this, the LOGIN button goes nowhere and every API
    // call 403s, which the UI reports as "Could not load the page".
    loginLink: `${BASE}/accounts/login/`,
    // Chiron's default is "/sso/?logout", its own sites' sign-on. Here that is a page
    // that does not exist, and the UI goes there from its Logout button and after an
    // hour without activity. The deployment's Django signs out at this address
    // (chiron_mcp/header_login.py, SignOutMiddleware) and then says so.
    logoutLink: `${BASE}/accounts/logout/`,
    logo: `${BASE}/vite.svg`,
    nav: [
      { label: "Dataset Home", link: "/dataset", icon: <HomeIcon /> },
      { label: "Query", link: "/query", icon: <SearchIcon /> },
      { label: "Results", link: "/results", icon: <TableChartIcon /> },
      { label: "Reports", link: "/reports", icon: <FileCopyIcon /> },
      { label: "Aggregate", link: "/aggregate", icon: <AddChartIcon /> },
      ...(ASK_URL ? [{ label: "Ask", link: "/ask", icon: <AskIcon /> }] : []),
    ],
  },
};
