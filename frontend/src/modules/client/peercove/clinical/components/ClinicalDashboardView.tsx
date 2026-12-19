"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  CheckCircle2,
  ClipboardList,
  FileCheck2,
  FilePenLine,
  Lock,
  Pill,
  Plus,
  RefreshCw,
  Stethoscope,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { DashboardRole } from "@/modules/client/peercove-dashboard/dashboard-data";
import {
  PeerCoveA2UICard,
  type PeerCoveA2UISurface,
} from "@/modules/client/peercove/member/components/PeerCoveA2UICard";

interface ClinicalNoteItem {
  id: string;
  patientId: string;
  encounterId: string;
  noteFormat: "SOAP" | "DAP" | "BIRP";
  status: "DRAFT" | "PENDING_REVIEW" | "SIGNED" | "AMENDED";
  content: string;
  signedAt?: string | null;
  signedByUserId?: string | null;
  amendments?: Array<{
    id: string;
    reason: string;
    addendum: string;
    authorUserId: string;
    createdAt?: string | null;
  }>;
}

interface ClinicalOverviewData {
  live?: boolean;
  patients: Array<{ id: string; memberId: string; fullName: string; jurisdictionState?: string; clinicalConsentGranted: boolean }>;
  practitioners: Array<{ id: string; displayName: string; roleCode: string; specialty: string; licenseNumber: string; licensingState: string }>;
  episodes: Array<{ id: string; patientId: string; title: string; status: string }>;
  encounters: Array<{ id: string; episodeId: string; patientId: string; encounterType: string; status: string; livekitRoomName?: string }>;
  conditions: Array<{ id: string; patientId: string; codingSystem: string; code: string; displayName: string; clinicalStatus: string }>;
  assessments: Array<{ id: string; patientId: string; instrument: string; totalScore: number; severityBand: string }>;
  notes: ClinicalNoteItem[];
  carePlans: Array<{ id: string; patientId: string; title: string; status: string; goals: string[]; interventions: string[] }>;
  medicationRequests: Array<{ id: string; patientId: string; medicationName: string; dosageInstruction: string; status: string }>;
}

const emptyOverview: ClinicalOverviewData = {
  patients: [],
  practitioners: [],
  episodes: [],
  encounters: [],
  conditions: [],
  assessments: [],
  notes: [],
  carePlans: [],
  medicationRequests: [],
};

export function ClinicalDashboardView({ role }: { role: DashboardRole }) {
  const [data, setData] = useState<ClinicalOverviewData>(emptyOverview);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"notes" | "assessments" | "conditions" | "care-plans" | "medications">("notes");

  // New clinical note state
  const [noteFormat, setNoteFormat] = useState<"SOAP" | "DAP" | "BIRP">("SOAP");
  const [noteContent, setNoteContent] = useState("");
  const [amendReason, setAmendReason] = useState<Record<string, string>>({});
  const [amendText, setAmendText] = useState<Record<string, string>>({});

  // New assessment state
  const [instrument, setInstrument] = useState<"PHQ-9" | "GAD-7" | "PCL-5" | "AUDIT-C">("PHQ-9");
  const [assessmentScore, setAssessmentScore] = useState("10");

  // New condition state
  const [codingSystem, setCodingSystem] = useState<"ICD-11" | "DSM-5">("ICD-11");
  const [condCode, setCondCode] = useState("6B00");
  const [condName, setCondName] = useState("");

  // New medication state (psychiatrist only)
  const [medName, setMedName] = useState("");
  const [medDosage, setMedDosage] = useState("");

  // New care plan state
  const [cpTitle, setCpTitle] = useState("");
  const [cpGoal, setCpGoal] = useState("");
  const [cpIntervention, setCpIntervention] = useState("");

  const isPsychiatrist = role.id === "psychiatrist";

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/peercove/clinical/overview", { cache: "no-store" });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.error || `HTTP ${res.status}`);
      }
      const json = await res.json();
      setData({ ...emptyOverview, ...json });
    } catch (err: any) {
      setError(err?.message || "Unable to load Tier 3 Clinical EMR data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const activePatient = data.patients[0];
  const activeEpisode = data.episodes[0];
  const activeEncounter = data.encounters[0];

  async function handleCreateNote() {
    if (!activePatient || !activeEncounter || !noteContent.trim()) return;
    setError(null);
    const res = await fetch("/api/peercove/clinical/notes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        patient_id: activePatient.id,
        episode_id: activeEpisode?.id,
        encounter_id: activeEncounter.id,
        note_format: noteFormat,
        content: noteContent.trim(),
      }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      setError(body.error || "Failed to create draft note");
      return;
    }
    setNoteContent("");
    await loadOverview();
  }

  async function handleNoteAction(noteId: string, action: "submit-review" | "sign" | "amend") {
    setError(null);
    const payload: Record<string, unknown> = { action };
    if (action === "amend") {
      const reason = (amendReason[noteId] || "").trim();
      const addendum = (amendText[noteId] || "").trim();
      if (!reason || !addendum) {
        setError("Reason and addendum text are required to amend a signed note.");
        return;
      }
      payload.reason = reason;
      payload.addendum = addendum;
    }
    const res = await fetch(`/api/peercove/clinical/notes/${encodeURIComponent(noteId)}/action`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      setError(body.error || `Failed to ${action} note`);
      return;
    }
    if (action === "amend") {
      setAmendReason((prev) => ({ ...prev, [noteId]: "" }));
      setAmendText((prev) => ({ ...prev, [noteId]: "" }));
    }
    await loadOverview();
  }

  async function handleCreateAssessment() {
    if (!activePatient) return;
    setError(null);
    const res = await fetch("/api/peercove/clinical/assessments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        patient_id: activePatient.id,
        encounter_id: activeEncounter?.id,
        instrument,
        total_score: Number(assessmentScore) || 0,
      }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      setError(body.error || "Failed to record assessment");
      return;
    }
    await loadOverview();
  }

  async function handleCreateCondition() {
    if (!activePatient || !condCode.trim() || !condName.trim()) return;
    setError(null);
    const res = await fetch("/api/peercove/clinical/conditions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        patient_id: activePatient.id,
        episode_id: activeEpisode?.id,
        coding_system: codingSystem,
        code: condCode.trim(),
        display_name: condName.trim(),
      }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      setError(body.error || "Failed to record condition");
      return;
    }
    setCondName("");
    await loadOverview();
  }

  async function handleCreateMedication() {
    if (!activePatient || !medName.trim() || !medDosage.trim()) return;
    setError(null);
    const res = await fetch("/api/peercove/clinical/medication-requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        patient_id: activePatient.id,
        episode_id: activeEpisode?.id,
        encounter_id: activeEncounter?.id,
        medication_name: medName.trim(),
        dosage_instruction: medDosage.trim(),
      }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      setError(body.error || "Failed to issue medication request");
      return;
    }
    setMedName("");
    setMedDosage("");
    await loadOverview();
  }

  async function handleCreateCarePlan() {
    if (!activePatient || !cpTitle.trim()) return;
    setError(null);
    const res = await fetch("/api/peercove/clinical/care-plans", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        patient_id: activePatient.id,
        episode_id: activeEpisode?.id,
        title: cpTitle.trim(),
        goals: cpGoal.trim() ? [cpGoal.trim()] : [],
        interventions: cpIntervention.trim() ? [cpIntervention.trim()] : [],
      }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      setError(body.error || "Failed to create care plan");
      return;
    }
    setCpTitle("");
    setCpGoal("");
    setCpIntervention("");
    await loadOverview();
  }

  return (
    <div className="space-y-6 py-2">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-emerald-700 dark:text-emerald-400">
            Tier 3 · HL7 FHIR R4 Clinical EMR
          </p>
          <h1 className="text-2xl font-bold tracking-tight">{role.welcome}</h1>
          <p className="text-sm text-muted-foreground">{role.summary}</p>
        </div>
        <Button variant="outline" size="sm" onClick={() => void loadOverview()} disabled={loading}>
          <RefreshCw className={`size-4 mr-2 ${loading ? "animate-spin" : ""}`} />
          Refresh EMR
        </Button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-sm text-rose-900 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-200">
          {error}
        </div>
      )}

      {/* Summary KPIs */}
      <div className="grid gap-3 sm:gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Patients</CardDescription>
            <CardTitle className="text-2xl">{data.patients.length}</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            {activePatient ? `Active: ${activePatient.fullName} (${activePatient.jurisdictionState || "IN"})` : "No patient selected"}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Episodes & Encounters</CardDescription>
            <CardTitle className="text-2xl">
              {data.episodes.length} / {data.encounters.length}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            {activeEpisode ? activeEpisode.title : "EpisodeOfCare & Encounter"}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Clinical Notes (AES-256-GCM)</CardDescription>
            <CardTitle className="text-2xl">{data.notes.length}</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Signed/Immutable: {data.notes.filter((n) => n.status === "SIGNED" || n.status === "AMENDED").length}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Assessments & Rx</CardDescription>
            <CardTitle className="text-2xl">
              {data.assessments.length} / {data.medicationRequests.length}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            PHQ-9/GAD-7 & MedicationRequest
          </CardContent>
        </Card>
      </div>

      {/* Official @a2ui/react/v0_8 Declarative Clinical Summary Surface */}
      {activePatient && (
        <PeerCoveA2UICard
          surface={
            {
              surfaceId: `a2ui-clinical-${activePatient.id}`,
              cardType: "stepped_care_pathway_card",
              title: `Active Patient: ${activePatient.fullName}`,
              subtitle: activeEpisode
                ? `Episode: ${activeEpisode.title} (${activeEpisode.status})`
                : "Tier 3 HL7 FHIR R4 Clinical Episode",
              badges: ["Tier 3 EMR", "A2UI v0.8", role.shortTitle],
              metrics: [
                {
                  label: "Notes (Signed/Total)",
                  value: `${data.notes.filter((n) => n.status === "SIGNED" || n.status === "AMENDED").length}/${data.notes.length}`,
                  tone: "positive",
                },
                {
                  label: "Assessments",
                  value: String(data.assessments.length),
                  tone: "neutral",
                },
                {
                  label: "Care Plans",
                  value: String(data.carePlans.length),
                  tone: "positive",
                },
              ],
            } satisfies PeerCoveA2UISurface
          }
          onAction={() => {}}
        />
      )}

      {/* Tab Bar */}
      <div className="flex gap-2 overflow-x-auto pb-2 border-b">
        <Button
          variant={activeTab === "notes" ? "default" : "outline"}
          size="sm"
          onClick={() => setActiveTab("notes")}
        >
          <FilePenLine className="size-4 mr-1.5" />
          Clinical Notes ({data.notes.length})
        </Button>
        <Button
          variant={activeTab === "assessments" ? "default" : "outline"}
          size="sm"
          onClick={() => setActiveTab("assessments")}
        >
          <Activity className="size-4 mr-1.5" />
          Assessments ({data.assessments.length})
        </Button>
        <Button
          variant={activeTab === "conditions" ? "default" : "outline"}
          size="sm"
          onClick={() => setActiveTab("conditions")}
        >
          <Stethoscope className="size-4 mr-1.5" />
          Conditions ({data.conditions.length})
        </Button>
        <Button
          variant={activeTab === "care-plans" ? "default" : "outline"}
          size="sm"
          onClick={() => setActiveTab("care-plans")}
        >
          <ClipboardList className="size-4 mr-1.5" />
          Care Plans ({data.carePlans.length})
        </Button>
        <Button
          variant={activeTab === "medications" ? "default" : "outline"}
          size="sm"
          onClick={() => setActiveTab("medications")}
        >
          <Pill className="size-4 mr-1.5" />
          Medication Requests ({data.medicationRequests.length})
        </Button>
      </div>

      {/* Tab 1: Clinical Notes & Immutability Lifecycle */}
      {activeTab === "notes" && (
        <div className="grid gap-6 lg:grid-cols-5">
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Draft Clinical Note</CardTitle>
              <CardDescription>
                Encrypted with AES-256-GCM. Lifecycle: DRAFT → PENDING_REVIEW → SIGNED → AMENDED.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex gap-2">
                {(["SOAP", "DAP", "BIRP"] as const).map((fmt) => (
                  <Button
                    key={fmt}
                    type="button"
                    size="sm"
                    variant={noteFormat === fmt ? "default" : "outline"}
                    onClick={() => setNoteFormat(fmt)}
                  >
                    {fmt}
                  </Button>
                ))}
              </div>
              <Textarea
                rows={6}
                placeholder={`Enter ${noteFormat} clinical documentation...`}
                value={noteContent}
                onChange={(e) => setNoteContent(e.target.value)}
              />
              <Button
                className="w-full"
                onClick={() => void handleCreateNote()}
                disabled={!activePatient || !activeEncounter || !noteContent.trim()}
              >
                <Plus className="size-4 mr-1.5" />
                Save Draft Note
              </Button>
            </CardContent>
          </Card>

          <div className="space-y-4 lg:col-span-3">
            {data.notes.length === 0 && (
              <Card>
                <CardContent className="py-8 text-center text-sm text-muted-foreground">
                  No clinical notes recorded yet for this episode.
                </CardContent>
              </Card>
            )}
            {data.notes.map((note) => {
              const isImmutable = note.status === "SIGNED" || note.status === "AMENDED";
              return (
                <Card key={note.id}>
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Badge variant="outline">{note.noteFormat}</Badge>
                        <Badge
                          variant={isImmutable ? "default" : "secondary"}
                          className="gap-1"
                        >
                          {isImmutable && <Lock className="size-3" />}
                          {note.status}
                        </Badge>
                      </div>
                      {note.signedAt && (
                        <span className="text-xs text-muted-foreground">
                          Signed by {note.signedByUserId}
                        </span>
                      )}
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    <p className="whitespace-pre-wrap text-sm">{note.content}</p>

                    {!isImmutable && (
                      <div className="flex flex-wrap gap-2 pt-1">
                        {note.status === "DRAFT" && (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => void handleNoteAction(note.id, "submit-review")}
                          >
                            <ClipboardList className="size-3.5 mr-1.5" />
                            Submit for Review
                          </Button>
                        )}
                        <Button
                          size="sm"
                          onClick={() => void handleNoteAction(note.id, "sign")}
                        >
                          <FileCheck2 className="size-3.5 mr-1.5" />
                          Sign & Lock (Immutable)
                        </Button>
                      </div>
                    )}

                    {note.amendments && note.amendments.length > 0 && (
                      <div className="space-y-2 border-t pt-3">
                        <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                          Addendums (clinical_amendments)
                        </p>
                        {note.amendments.map((am) => (
                          <div key={am.id} className="rounded-lg bg-muted/60 p-2.5 text-xs space-y-1">
                            <p className="font-medium">Reason: {am.reason}</p>
                            <p>{am.addendum}</p>
                          </div>
                        ))}
                      </div>
                    )}

                    {isImmutable && (
                      <div className="space-y-2 border-t pt-3">
                        <p className="text-xs font-medium text-muted-foreground">
                          Append Immutable Addendum
                        </p>
                        <div className="grid gap-2 sm:grid-cols-2">
                          <Input
                            placeholder="Amendment reason"
                            value={amendReason[note.id] || ""}
                            onChange={(e) =>
                              setAmendReason((prev) => ({ ...prev, [note.id]: e.target.value }))
                            }
                          />
                          <Input
                            placeholder="Addendum text"
                            value={amendText[note.id] || ""}
                            onChange={(e) =>
                              setAmendText((prev) => ({ ...prev, [note.id]: e.target.value }))
                            }
                          />
                        </div>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => void handleNoteAction(note.id, "amend")}
                        >
                          Append Amendment
                        </Button>
                      </div>
                    )}
                  </CardContent>
                </Card>
              );
            })}
          </div>
        </div>
      )}

      {/* Tab 2: Assessments */}
      {activeTab === "assessments" && (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Record Screener (QuestionnaireResponse)</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex flex-wrap gap-1.5">
                {(["PHQ-9", "GAD-7", "PCL-5", "AUDIT-C"] as const).map((inst) => (
                  <Button
                    key={inst}
                    size="sm"
                    variant={instrument === inst ? "default" : "outline"}
                    onClick={() => setInstrument(inst)}
                  >
                    {inst}
                  </Button>
                ))}
              </div>
              <Input
                type="number"
                min={0}
                max={80}
                value={assessmentScore}
                onChange={(e) => setAssessmentScore(e.target.value)}
                placeholder="Total score"
              />
              <Button className="w-full" onClick={() => void handleCreateAssessment()} disabled={!activePatient}>
                Save Assessment
              </Button>
            </CardContent>
          </Card>

          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Recorded Assessments</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {data.assessments.map((a) => (
                <div key={a.id} className="flex items-center justify-between rounded-lg border p-3 text-sm">
                  <div>
                    <span className="font-semibold">{a.instrument}</span>
                    <span className="ml-2 text-muted-foreground">Score: {a.totalScore}</span>
                  </div>
                  <Badge variant="outline">{a.severityBand}</Badge>
                </div>
              ))}
              {data.assessments.length === 0 && (
                <p className="text-sm text-muted-foreground">No assessments recorded yet.</p>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {/* Tab 3: Conditions */}
      {activeTab === "conditions" && (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Diagnose Condition (DSM-5 / ICD-11)</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex gap-2">
                {(["ICD-11", "DSM-5"] as const).map((sys) => (
                  <Button
                    key={sys}
                    size="sm"
                    variant={codingSystem === sys ? "default" : "outline"}
                    onClick={() => setCodingSystem(sys)}
                  >
                    {sys}
                  </Button>
                ))}
              </div>
              <Input
                value={condCode}
                onChange={(e) => setCondCode(e.target.value)}
                placeholder="Code (e.g. 6B00)"
              />
              <Input
                value={condName}
                onChange={(e) => setCondName(e.target.value)}
                placeholder="Condition display name"
              />
              <Button className="w-full" onClick={() => void handleCreateCondition()} disabled={!activePatient || !condName.trim()}>
                Record Condition
              </Button>
            </CardContent>
          </Card>

          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Active Clinical Conditions</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {data.conditions.map((c) => (
                <div key={c.id} className="flex items-center justify-between rounded-lg border p-3 text-sm">
                  <div>
                    <Badge variant="outline" className="mr-2">{c.codingSystem} {c.code}</Badge>
                    <span className="font-medium">{c.displayName}</span>
                  </div>
                  <Badge variant="secondary">{c.clinicalStatus}</Badge>
                </div>
              ))}
              {data.conditions.length === 0 && (
                <p className="text-sm text-muted-foreground">No conditions recorded yet.</p>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {/* Tab 4: Care Plans */}
      {activeTab === "care-plans" && (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Create Care Plan (FHIR CarePlan)</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Input
                value={cpTitle}
                onChange={(e) => setCpTitle(e.target.value)}
                placeholder="Care plan title"
              />
              <Input
                value={cpGoal}
                onChange={(e) => setCpGoal(e.target.value)}
                placeholder="Primary goal"
              />
              <Input
                value={cpIntervention}
                onChange={(e) => setCpIntervention(e.target.value)}
                placeholder="Planned intervention"
              />
              <Button className="w-full" onClick={() => void handleCreateCarePlan()} disabled={!activePatient || !cpTitle.trim()}>
                Save Care Plan
              </Button>
            </CardContent>
          </Card>

          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Active Care Plans</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {data.carePlans.map((cp) => (
                <div key={cp.id} className="rounded-lg border p-3 text-sm space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">{cp.title}</span>
                    <Badge variant="outline">{cp.status}</Badge>
                  </div>
                  {cp.goals.length > 0 && (
                    <p className="text-xs text-muted-foreground">Goals: {cp.goals.join(", ")}</p>
                  )}
                  {cp.interventions.length > 0 && (
                    <p className="text-xs text-muted-foreground">Interventions: {cp.interventions.join(", ")}</p>
                  )}
                </div>
              ))}
              {data.carePlans.length === 0 && (
                <p className="text-sm text-muted-foreground">No care plans recorded yet.</p>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {/* Tab 5: Medication Requests */}
      {activeTab === "medications" && (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Issue MedicationRequest</CardTitle>
              <CardDescription>
                {isPsychiatrist
                  ? "Authorized psychiatrist prescribing."
                  : "Read-only: only a licensed Psychiatrist can author prescriptions."}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <Input
                value={medName}
                onChange={(e) => setMedName(e.target.value)}
                placeholder="Medication name & strength"
                disabled={!isPsychiatrist}
              />
              <Input
                value={medDosage}
                onChange={(e) => setMedDosage(e.target.value)}
                placeholder="Dosage instruction"
                disabled={!isPsychiatrist}
              />
              <Button
                className="w-full"
                onClick={() => void handleCreateMedication()}
                disabled={!isPsychiatrist || !activePatient || !medName.trim() || !medDosage.trim()}
              >
                <CheckCircle2 className="size-4 mr-1.5" />
                Authorize Prescription
              </Button>
            </CardContent>
          </Card>

          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Medication Requests</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {data.medicationRequests.map((m) => (
                <div key={m.id} className="flex items-center justify-between rounded-lg border p-3 text-sm">
                  <div>
                    <p className="font-semibold">{m.medicationName}</p>
                    <p className="text-xs text-muted-foreground">{m.dosageInstruction}</p>
                  </div>
                  <Badge variant="outline">{m.status}</Badge>
                </div>
              ))}
              {data.medicationRequests.length === 0 && (
                <p className="text-sm text-muted-foreground">No medication requests authored yet.</p>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
