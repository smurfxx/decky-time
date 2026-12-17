import { fetchNoCors } from "@decky/api";

// Updates come from the GitHub releases of this repository: the newest
// release must have the plugin zip (built by `pnpm run package`) attached.
export const REPO = "smurfxx/decky-time";
// Must match "name" in plugin.json: Decky uses it to find and replace the
// installed copy.
export const PLUGIN_NAME = "Decky Time";

export interface UpdateInfo {
  version: string;
  url: string;
  page: string;
}

function parts(v: string): number[] {
  return v
    .replace(/^v/i, "")
    .split(/[.+-]/)
    .slice(0, 3)
    .map((n) => parseInt(n, 10) || 0);
}

/** true when version a is newer than version b */
export function isNewer(a: string, b: string): boolean {
  const pa = parts(a);
  const pb = parts(b);
  for (let i = 0; i < 3; i++) {
    if ((pa[i] ?? 0) !== (pb[i] ?? 0)) return (pa[i] ?? 0) > (pb[i] ?? 0);
  }
  return false;
}

/** The latest release if it is newer than `current`, otherwise null. */
export async function checkForUpdate(current: string): Promise<UpdateInfo | null> {
  const res = await fetchNoCors(`https://api.github.com/repos/${REPO}/releases/latest`, {
    headers: { Accept: "application/vnd.github+json" },
  });
  if (!res.ok) throw new Error(`GitHub answered ${res.status}`);
  const release = await res.json();
  const version = String(release.tag_name ?? "").replace(/^v/i, "");
  const asset = (release.assets ?? []).find((a: { name: string }) => a.name.endsWith(".zip"));
  if (!version || !asset) return null;
  if (current && !isNewer(version, current)) return null;
  return { version, url: asset.browser_download_url, page: release.html_url };
}

const INSTALL_TYPE_UPDATE = 2;

/**
 * Ask Decky Loader to install the update. Decky shows its own confirmation
 * dialog, then downloads the zip, replaces the plugin and reloads it, the
 * same way it does for "Install plugin from URL".
 */
export async function installUpdate(info: UpdateInfo): Promise<void> {
  const backend = (window as any).DeckyBackend;
  if (!backend?.call) throw new Error("Decky Loader API not available");
  await backend.call("utilities/install_plugin", info.url, PLUGIN_NAME, info.version, "", INSTALL_TYPE_UPDATE);
}
