// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Settings page: loads the user's settings once, then renders a stack of
// independent, self-contained sections. Each section owns its own state and
// only receives `settings` (+ `user` where needed) plus an `onSaved` callback
// that re-fetches the shared settings object so other sections stay in sync.
//
// The section components live in ../components/settings/ — see primitives.jsx
// for the shared building blocks (Section, Rows, SettingRow, FieldRow,
// ModeSetting, useSaveStatus) every section is drawn with.
import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";

import ProfileSection from "../components/settings/ProfileSection";
import AppearanceSection from "../components/settings/AppearanceSection";
import TutorialSection from "../components/settings/TutorialSection";
import ZonesSection from "../components/settings/ZonesSection";
import GoalsSection from "../components/settings/GoalsSection";
import TrainingSection from "../components/settings/TrainingSection";
import StrengthSection from "../components/settings/StrengthSection";
import WatchSection from "../components/settings/WatchSection";
import PrivacySummarySection from "../components/settings/PrivacySummarySection";
import FitFilesSection from "../components/settings/FitFilesSection";
import BackupSection from "../components/settings/BackupSection";
import UserManagementSection from "../components/settings/UserManagementSection";
import VersionSection from "../components/settings/VersionSection";
import DangerZoneSection from "../components/settings/DangerZoneSection";
import DonateSection from "../components/settings/DonateSection";
import PageHeader from "../components/ui/PageHeader";

export default function Settings() {
  const { user } = useAuth();
  const [settings, setSettings] = useState(null);
  const [loading,  setLoading]  = useState(true);

  async function loadSettings() {
    try {
      const s = await api.getSettings();
      setSettings(s);
    } catch {
      // sections degrade gracefully with null settings
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { loadSettings(); }, []);

  async function handleSaved() {
    try {
      const s = await api.getSettings();
      setSettings(s);
    } catch { /* ignore */ }
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="spinner w-6 h-6" />
      </div>
    );
  }

  return (
    <div className="p-5 max-w-2xl mx-auto space-y-6">
      <PageHeader title="Settings" subtitle="Manage your profile, training zones, and preferences." />

      {/* The phone's order, card for card (SettingsScreen.kt), so a setting
          is found in the same place on both. Where the phone has a card the
          web has no use for (offline maps, its server sign-in), the web has
          its own in that place (activity files, user management). */}
      <ProfileSection user={user} settings={settings} onSaved={handleSaved} />
      <AppearanceSection />
      <TutorialSection />
      <ZonesSection settings={settings} onSaved={handleSaved} />
      <GoalsSection settings={settings} onSaved={handleSaved} />
      <TrainingSection settings={settings} onSaved={handleSaved} />
      <StrengthSection settings={settings} onSaved={handleSaved} />
      <WatchSection settings={settings} onSaved={handleSaved} />
      <PrivacySummarySection settings={settings} onSaved={handleSaved} />
      <FitFilesSection />
      <BackupSection />
      <UserManagementSection />
      <VersionSection />
      <DangerZoneSection />
      <DonateSection />
    </div>
  );
}
