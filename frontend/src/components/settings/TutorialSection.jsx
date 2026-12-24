// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Tutorial controls: master on/off for the guided in-app tips and a button to
// replay the whole tour. State lives in TourContext (synced to the account), so
// this section takes no props. Also the anchor for the Settings page's own tip.
import { useNavigate } from "react-router-dom";
import { Section, Rows, SettingRow } from "./primitives";
import Switch from "../ui/Switch";
import { useTour } from "../tour/TourContext";

export default function TutorialSection() {
  const navigate = useNavigate();
  const { enabled, setToursEnabled, restartTutorial } = useTour();

  function handleRestart() {
    restartTutorial();
    navigate("/"); // Dashboard, so the first tour fires immediately.
  }

  return (
    <Section title="Tutorial">
      <div data-tour="settings-tutorial">
        <Rows>
          <SettingRow title="Show tutorial tips" detail="Guided tips appear the first time you open each page.">
            <Switch checked={enabled} onChange={setToursEnabled} label="Show tutorial tips" />
          </SettingRow>
          <SettingRow title="Replay the tutorial" detail="Start over from the Dashboard and see every page's tips again.">
            <button type="button" onClick={handleRestart} className="btn btn-primary btn-sm">Restart</button>
          </SettingRow>
        </Rows>
      </div>
    </Section>
  );
}
