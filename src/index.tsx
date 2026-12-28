import {
  ButtonItem,
  DropdownItem,
  PanelSection,
  PanelSectionRow,
  Router,
  SliderField,
  ToggleField,
  staticClasses,
} from "@decky/ui";
import { callable, definePlugin, toaster, useQuickAccessVisible } from "@decky/api";
import { useEffect, useRef, useState } from "react";
import { FaClock } from "react-icons/fa";
import { UpdateInfo, checkForUpdate, installUpdate } from "./updater";

type Style = "segment" | "dots";

interface Settings {
  enabled: boolean;
  only_in_game: boolean;
  size: number;
  x: number;
  y: number;
  margin: number;
  color: string;
  opacity: number;
  bg_opacity: number;
  bg_color: string;
  style: Style;
  format24: boolean;
  show_seconds: boolean;
  show_ampm: boolean;
  blink_colon: boolean;
  show_battery: boolean;
  show_fps: boolean;
  scale_with_resolution: boolean;
  check_updates: boolean;
}

interface Status {
  running: boolean;
  error: string;
  fps_error: string;
  version: string;
}

const getSettings = callable<[], Settings>("get_settings");
const setSettings = callable<[changes: Partial<Settings>], Settings>("set_settings");
const resetSettings = callable<[], Settings>("reset_settings");
const setInGame = callable<[inGame: boolean], void>("set_in_game");
const getStatus = callable<[], Status>("get_status");

const COLORS = [
  { data: "#FFFFFF", label: "White" },
  { data: "#000000", label: "Black" },
  { data: "#B0B0B0", label: "Grey" },
  { data: "#FF4040", label: "Red" },
  { data: "#FF9A2E", label: "Orange" },
  { data: "#FFE14D", label: "Yellow" },
  { data: "#4CFF6A", label: "Green" },
  { data: "#3FE0FF", label: "Cyan" },
  { data: "#4D8BFF", label: "Blue" },
  { data: "#B46BFF", label: "Purple" },
  { data: "#FF66C4", label: "Pink" },
];

const POSITIONS: { data: string; label: string; x: number; y: number }[] = [
  { data: "tr", label: "Top right", x: 100, y: 0 },
  { data: "tc", label: "Top center", x: 50, y: 0 },
  { data: "tl", label: "Top left", x: 0, y: 0 },
  { data: "ml", label: "Middle left", x: 0, y: 50 },
  { data: "c", label: "Center", x: 50, y: 50 },
  { data: "mr", label: "Middle right", x: 100, y: 50 },
  { data: "bl", label: "Bottom left", x: 0, y: 100 },
  { data: "bc", label: "Bottom center", x: 50, y: 100 },
  { data: "br", label: "Bottom right", x: 100, y: 100 },
];

// ---------------------------------------------------------------- updates

let availableUpdate: UpdateInfo | null = null;
let notifiedVersion = "";
const updateListeners = new Set<(u: UpdateInfo | null) => void>();

function setAvailableUpdate(u: UpdateInfo | null) {
  availableUpdate = u;
  updateListeners.forEach((l) => l(u));
}

async function runUpdateCheck(notify: boolean): Promise<UpdateInfo | null> {
  const { version } = await getStatus();
  const update = await checkForUpdate(version);
  setAvailableUpdate(update);
  if (update && notify && notifiedVersion !== update.version) {
    notifiedVersion = update.version;
    toaster.toast({
      title: "Decky Time update available",
      body: `Version ${update.version} is ready: open Decky Time to install it.`,
    });
  }
  return update;
}

function Updates({ settings, update }: { settings: Settings; update: (c: Partial<Settings>, immediate?: boolean) => void }) {
  const [version, setVersion] = useState("");
  const [info, setInfo] = useState<UpdateInfo | null>(availableUpdate);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getStatus().then((s) => setVersion(s.version)).catch(() => undefined);
    updateListeners.add(setInfo);
    return () => {
      updateListeners.delete(setInfo);
    };
  }, []);

  const check = async () => {
    setBusy(true);
    setMessage("Checking…");
    try {
      const u = await runUpdateCheck(false);
      setMessage(u ? "" : "You have the latest version.");
    } catch (e) {
      setMessage(`Cannot check for updates: ${e}`);
    } finally {
      setBusy(false);
    }
  };

  const install = async () => {
    if (!info) return;
    setBusy(true);
    try {
      await installUpdate(info);
      setMessage("Confirm the installation in the Decky dialog.");
    } catch (e) {
      setMessage(`Cannot start the update: ${e}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <PanelSection title={version ? `Updates (installed: ${version})` : "Updates"}>
      <PanelSectionRow>
        <ToggleField
          label="Check for updates automatically"
          checked={settings.check_updates}
          onChange={(v) => update({ check_updates: v }, true)}
        />
      </PanelSectionRow>
      {info ? (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={install}>
            Install version {info.version}
          </ButtonItem>
        </PanelSectionRow>
      ) : (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={check}>
            Check for updates
          </ButtonItem>
        </PanelSectionRow>
      )}
      {message && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", wordBreak: "break-word" }}>{message}</div>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}

// ---------------------------------------------------------------- panel

function positionKey(s: Settings): string {
  return POSITIONS.find((p) => p.x === s.x && p.y === s.y)?.data ?? "custom";
}

function Content() {
  const [settings, setLocal] = useState<Settings | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const pending = useRef<Partial<Settings>>({});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const visible = useQuickAccessVisible();

  useEffect(() => {
    getSettings().then(setLocal);
    return () => flush();
  }, []);

  // Steam can keep the panel mounted after closing the menu: only poll the
  // status while someone is looking at it.
  useEffect(() => {
    if (!visible) return undefined;
    const refresh = () => getStatus().then(setStatus).catch(() => undefined);
    refresh();
    const id = setInterval(refresh, 2000);
    return () => clearInterval(id);
  }, [visible]);

  const flush = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    const changes = pending.current;
    pending.current = {};
    if (Object.keys(changes).length) setSettings(changes);
  };

  // Update the panel immediately, send to the backend debounced so that
  // dragging a slider does not rewrite the settings file on every step.
  const update = (changes: Partial<Settings>, immediate = false) => {
    setLocal((s) => (s ? { ...s, ...changes } : s));
    pending.current = { ...pending.current, ...changes };
    if (timer.current) clearTimeout(timer.current);
    if (immediate) flush();
    else timer.current = setTimeout(flush, 150);
  };

  if (!settings) {
    return (
      <PanelSection>
        <PanelSectionRow>Loading…</PanelSectionRow>
      </PanelSection>
    );
  }

  const s = settings;
  return (
    <>
      <PanelSection>
        <PanelSectionRow>
          <ToggleField
            label="Show clock"
            checked={s.enabled}
            onChange={(v) => update({ enabled: v }, true)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Only while a game is running"
            checked={s.only_in_game}
            onChange={(v) => update({ only_in_game: v }, true)}
          />
        </PanelSectionRow>
        {status && s.enabled && !status.running && status.error && (
          <PanelSectionRow>
            <div style={{ color: "#ff8080", fontSize: "12px", wordBreak: "break-word" }}>
              {status.error}
            </div>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Size & position">
        <PanelSectionRow>
          <SliderField
            label="Size"
            value={s.size}
            min={12}
            max={300}
            step={2}
            showValue
            onChange={(v) => update({ size: v })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="Position"
            rgOptions={[...POSITIONS, ...(positionKey(s) === "custom" ? [{ data: "custom", label: "Custom" }] : [])].map(
              (p) => ({ data: p.data, label: p.label })
            )}
            selectedOption={positionKey(s)}
            onChange={(opt) => {
              const p = POSITIONS.find((p) => p.data === opt.data);
              if (p) update({ x: p.x, y: p.y }, true);
            }}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label="Horizontal (%)"
            value={s.x}
            min={0}
            max={100}
            step={1}
            showValue
            onChange={(v) => update({ x: v })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label="Vertical (%)"
            value={s.y}
            min={0}
            max={100}
            step={1}
            showValue
            onChange={(v) => update({ y: v })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Keep proportions on any screen"
            description="Size and margin are scaled from the Deck's screen to the current resolution, e.g. when docked to a TV or monitor."
            checked={s.scale_with_resolution}
            onChange={(v) => update({ scale_with_resolution: v }, true)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label="Edge margin (px)"
            value={s.margin}
            min={0}
            max={100}
            step={1}
            showValue
            onChange={(v) => update({ margin: v })}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Look">
        <PanelSectionRow>
          <DropdownItem
            label="Style"
            rgOptions={[
              { data: "segment", label: "7-segment" },
              { data: "dots", label: "Dot matrix" },
            ]}
            selectedOption={s.style}
            onChange={(opt) => update({ style: opt.data as Style }, true)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="Color"
            rgOptions={COLORS}
            selectedOption={s.color}
            onChange={(opt) => update({ color: opt.data }, true)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label="Opacity (%)"
            value={s.opacity}
            min={10}
            max={100}
            step={5}
            showValue
            onChange={(v) => update({ opacity: v })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label="Background opacity (%)"
            value={s.bg_opacity}
            min={0}
            max={100}
            step={5}
            showValue
            onChange={(v) => update({ bg_opacity: v })}
          />
        </PanelSectionRow>
        {s.bg_opacity > 0 && (
          <PanelSectionRow>
            <DropdownItem
              label="Background color"
              rgOptions={COLORS}
              selectedOption={s.bg_color}
              onChange={(opt) => update({ bg_color: opt.data }, true)}
            />
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Format">
        <PanelSectionRow>
          <ToggleField
            label="24-hour clock"
            checked={s.format24}
            onChange={(v) => update({ format24: v }, true)}
          />
        </PanelSectionRow>
        {!s.format24 && (
          <PanelSectionRow>
            <ToggleField
              label="Show AM/PM"
              checked={s.show_ampm}
              onChange={(v) => update({ show_ampm: v }, true)}
            />
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ToggleField
            label="Show seconds"
            checked={s.show_seconds}
            onChange={(v) => update({ show_seconds: v }, true)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Blinking colon"
            checked={s.blink_colon}
            onChange={(v) => update({ blink_colon: v }, true)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Show battery percentage"
            checked={s.show_battery}
            onChange={(v) => update({ show_battery: v }, true)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Show FPS"
            description="Frame rate of the running game, updated every 2 seconds. Uses a little more power."
            checked={s.show_fps}
            onChange={(v) => update({ show_fps: v }, true)}
          />
        </PanelSectionRow>
        {s.show_fps && status?.fps_error && (
          <PanelSectionRow>
            <div style={{ color: "#ff8080", fontSize: "12px", wordBreak: "break-word" }}>
              FPS {status.fps_error}
            </div>
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => resetSettings().then(setLocal)}>
            Reset to defaults
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      <Updates settings={s} update={update} />
    </>
  );
}

export default definePlugin(() => {
  // Tell the backend whether a game is running, for "Only while a game is running".
  let lastInGame: boolean | null = null;
  const pollGame = () => {
    let inGame = false;
    try {
      inGame = !!Router.MainRunningApp;
    } catch {
      inGame = false;
    }
    if (inGame !== lastInGame) {
      lastInGame = inGame;
      setInGame(inGame).catch(() => undefined);
    }
  };
  pollGame();
  // Steam tells us when a game starts or stops. MainRunningApp can lag behind
  // the event, so look again shortly after; the slow poll is a safety net.
  let gameChecks: ReturnType<typeof setTimeout>[] = [];
  let gameEvents: { unregister(): void } | undefined;
  try {
    gameEvents = SteamClient.GameSessions.RegisterForAppLifetimeNotifications(() => {
      gameChecks.forEach(clearTimeout);
      gameChecks = [0, 2000, 5000].map((ms) => setTimeout(pollGame, ms));
    });
  } catch (e) {
    console.warn("Decky Time: no game start/stop events, polling only", e);
  }
  const gamePoll = setInterval(pollGame, gameEvents ? 15000 : 2000);

  // Look for updates shortly after startup, then every 6 hours.
  const autoCheck = async () => {
    try {
      const settings = await getSettings();
      if (settings.check_updates) await runUpdateCheck(true);
    } catch (e) {
      console.warn("Decky Time: update check failed", e);
    }
  };
  const firstCheck = setTimeout(autoCheck, 30 * 1000);
  const updatePoll = setInterval(autoCheck, 6 * 60 * 60 * 1000);

  return {
    name: "Decky Time",
    titleView: <div className={staticClasses.Title}>Decky Time</div>,
    content: <Content />,
    icon: <FaClock />,
    onDismount() {
      gameEvents?.unregister();
      gameChecks.forEach(clearTimeout);
      clearInterval(gamePoll);
      clearTimeout(firstCheck);
      clearInterval(updatePoll);
    },
  };
});
