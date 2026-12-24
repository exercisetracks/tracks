// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// A standing, undismissable "support this project" card at the bottom of
// Settings — unlike DonateBanner, which is a gentle periodic nudge, this
// one is just always here for anyone who comes looking for it.
import { Section, SettingRow } from "./primitives";

export default function DonateSection() {
  return (
    <Section title="Support Tracks">
      <SettingRow title="Donate"
        detail="Tracks is free, open source, and ad-free. If it's useful to you, a donation helps keep it going.">
        <a href="https://ko-fi.com/hawkf" target="_blank" rel="noreferrer" className="btn btn-primary btn-sm">
          Donate
        </a>
      </SettingRow>
    </Section>
  );
}
