// The visual game never needs a cloud account or the leaderboard. Block this
// traffic locally. Distinguish a known transport read from any possible write.
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
const FIRESTORE_LISTEN = "/google.firestore.v1.Firestore/Listen/channel";

export function classifyFirebaseRequest(method, requestUrl) {
  const { hostname, pathname } = new URL(requestUrl);
  const readMethod = SAFE_METHODS.has(method);
  if (hostname === "identitytoolkit.googleapis.com" || hostname === "securetoken.googleapis.com" ||
      (hostname === "www.googleapis.com" && pathname.startsWith("/identitytoolkit/"))) {
    return "firebase_auth_disabled";
  }
  const firestore = hostname === "firestore.googleapis.com";
  if (firestore || hostname === "firebaseio.com" || hostname.endsWith(".firebaseio.com") ||
      hostname.endsWith(".firebasedatabase.app") || pathname.toLowerCase().includes("/documents:commit")) {
    if (pathname.toLowerCase().includes("documents:commit") ||
        pathname.toLowerCase().includes("documents:batchwrite") ||
        pathname === "/google.firestore.v1.Firestore/Write/channel") return "leaderboard_write_blocked";
    if (readMethod || (firestore && method === "POST" && pathname === FIRESTORE_LISTEN)) {
      return "firebase_rank_read_disabled";
    }
    return "leaderboard_write_blocked"; // unknown mutation-shaped traffic also fails closed
  }
  return null;
}
