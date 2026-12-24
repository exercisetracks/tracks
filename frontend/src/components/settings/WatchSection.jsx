// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Watch: pace coaching, then every device that has sent this account a file.
// One card, named as the phone's (SettingsScreen.WatchSection); it was two
// here (Devices, Watch Coaching).
//
// A device's switch is its claim: only activities from claimed devices count
// in metrics, charts and coaching. The primary watch is the one whose
// animations the planner trusts — it skips movements marked as not animating
// on it. /devices and /garmin/devices list the same devices, the second with
// is_primary; they are merged on serial number.
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Section, Rows, SettingRow, Badge, InlineError, useSaveStatus } from "./primitives";
import Switch from "../ui/Switch";

const COACHING_NOTE = "Planned runs carry pace targets the watch coaches you to. Sync the watch after changing it.";

export default function WatchSection({ settings, onSaved }) {
  const [devices, setDevices] = useState(null);
  const [garminDevices, setGarminDevices] = useState([]);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState("");
  const { status, startSave, markSaved, markError } = useSaveStatus();

  useEffect(() => {
    Promise.all([
      api.getDevices().catch(() => []),
      api.getGarminDevices().catch(() => []),
    ]).then(([d, g]) => { setDevices(d || []); setGarminDevices(g || []); });
  }, []);

  async function setCoaching(on) {
    startSave();
    try { await api.updateSettings({ pace_coaching: on }); await onSaved(); markSaved(); }
    catch { markError(); }
  }

  async function claim(device, on) {
    setBusy(device.id); setError("");
    try {
      const updated = on ? await api.claimDevice(device.id) : await api.unclaimDevice(device.id);
      setDevices(prev => prev.map(d => d.id === updated.id ? updated : d));
    } catch (e) {
      setError(e.message ?? "Failed to update device.");
    } finally { setBusy(null); }
  }

  async function makePrimary(device) {
    setBusy(device.id); setError("");
    try {
      await api.setPrimaryDevice(device.id);
      setGarminDevices((await api.getGarminDevices().catch(() => [])) || []);
    } catch (e) {
      setError(e.message ?? "Failed to set primary device.");
    } finally { setBusy(null); }
  }

  const isPrimary = (d) => garminDevices.some(g => g.serial_number === d.serial_number && g.is_primary);
  function label(d) {
    const parts = [d.manufacturer, d.product_name].filter(Boolean).map(p => p.replace(/_/g, " "));
    return parts.length ? parts.join(" ") : `Device ${d.id}`;
  }
  function detail(d) {
    return [d.serial_number && `Serial ${d.serial_number}`, d.software_version && `firmware ${d.software_version}`]
      .filter(Boolean).join(" · ");
  }

  return (
    <Section title="Watch" status={status} dataTour="settings-devices"
      info="Only activities from devices that are switched on here count in metrics, charts and coaching. The primary watch is the one the planner trusts for exercise animations.">
      <Rows>
        <SettingRow title="Pace coaching" info={COACHING_NOTE}>
          <Switch checked={settings?.pace_coaching ?? false} onChange={setCoaching}
            disabled={settings == null} label="Pace coaching" />
        </SettingRow>
        {devices === null ? (
          <div className="flex items-center gap-2 text-xs text-slate-400"><span className="spinner w-3.5 h-3.5" /> Loading…</div>
        ) : devices.length === 0 ? (
          <SettingRow title="No devices yet" detail="A device appears here once it has sent a file: from the phone, a docked watch or an upload." />
        ) : devices.map(d => (
          <SettingRow key={d.id} title={<span className="capitalize">{label(d)}</span>} detail={detail(d)}>
            {d.claimed && (isPrimary(d)
              ? <Badge tone="new">Primary</Badge>
              : <button type="button" className="btn btn-neutral btn-sm" disabled={busy === d.id}
                  onClick={() => makePrimary(d)}>Set primary</button>)}
            <Switch checked={!!d.claimed} onChange={on => claim(d, on)} disabled={busy === d.id}
              label={`Count activities from ${label(d)}`} />
          </SettingRow>
        ))}
      </Rows>
      <InlineError msg={error} />
    </Section>
  );
}
