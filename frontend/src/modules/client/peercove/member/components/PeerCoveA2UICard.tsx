"use client";

import React from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Activity,
  Calendar,
  HeartHandshake,
  PhoneCall,
  Sparkles,
  Wind,
  BookOpen,
  ShieldAlert,
} from "lucide-react";

export interface PeerCoveA2UIAction {
  id: string;
  label: string;
  actionType:
    | "open_schedule_modal"
    | "start_breathing"
    | "open_mood_modal"
    | "open_journal_modal"
    | "call_helpline"
    | "send_prompt";
  primary?: boolean;
  payload?: Record<string, any>;
}

export interface PeerCoveA2UIMetric {
  label: string;
  value: string;
  tone?: "neutral" | "positive" | "warning" | "critical";
}

export interface PeerCoveA2UISurface {
  surfaceId: string;
  version?: string;
  cardType:
    | "crisis_emergency_card"
    | "peer_listener_match_card"
    | "somatic_grounding_card"
    | "wellbeing_trend_card"
    | "stepped_care_pathway_card"
    | "intake_check_in_card";
  title: string;
  subtitle: string;
  badges?: string[];
  metrics?: PeerCoveA2UIMetric[];
  actions?: PeerCoveA2UIAction[];
}

interface PeerCoveA2UICardProps {
  surface: PeerCoveA2UISurface;
  onAction: (action: PeerCoveA2UIAction) => void;
}

const TONE_CLASSES: Record<string, string> = {
  neutral: "bg-muted/60 text-foreground border-border/60",
  positive: "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300 border-emerald-500/30",
  warning: "bg-amber-500/10 text-amber-800 dark:text-amber-300 border-amber-500/30",
  critical: "bg-rose-500/15 text-rose-800 dark:text-rose-300 border-rose-500/40",
};

function CardHeaderIcon({ cardType }: { cardType: PeerCoveA2UISurface["cardType"] }) {
  switch (cardType) {
    case "crisis_emergency_card":
      return <ShieldAlert className="size-4 text-rose-600 shrink-0" />;
    case "peer_listener_match_card":
      return <HeartHandshake className="size-4 text-emerald-600 shrink-0" />;
    case "somatic_grounding_card":
      return <Wind className="size-4 text-teal-600 shrink-0" />;
    case "wellbeing_trend_card":
      return <Activity className="size-4 text-emerald-600 shrink-0" />;
    default:
      return <Sparkles className="size-4 text-emerald-600 shrink-0" />;
  }
}

function ActionIcon({ actionType }: { actionType: PeerCoveA2UIAction["actionType"] }) {
  switch (actionType) {
    case "call_helpline":
      return <PhoneCall className="size-3.5" />;
    case "open_schedule_modal":
      return <Calendar className="size-3.5" />;
    case "start_breathing":
      return <Wind className="size-3.5" />;
    case "open_mood_modal":
      return <Activity className="size-3.5" />;
    case "open_journal_modal":
      return <BookOpen className="size-3.5" />;
    default:
      return <Sparkles className="size-3.5" />;
  }
}

export function PeerCoveA2UICard({ surface, onAction }: PeerCoveA2UICardProps) {
  const isCrisis = surface.cardType === "crisis_emergency_card";

  return (
    <div
      data-a2ui-surface-id={surface.surfaceId}
      data-a2ui-card-type={surface.cardType}
      className={`mt-3 rounded-2xl border p-3.5 space-y-3 shadow-xs ${
        isCrisis
          ? "border-rose-500/40 bg-rose-500/5"
          : "border-emerald-500/25 bg-background/80"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="space-y-0.5">
          <div className="flex items-center gap-1.5 text-xs font-bold text-foreground">
            <CardHeaderIcon cardType={surface.cardType} />
            <span>{surface.title}</span>
          </div>
          <p className="text-[11px] text-muted-foreground leading-snug">
            {surface.subtitle}
          </p>
        </div>
        {surface.badges && surface.badges.length > 0 && (
          <div className="flex flex-wrap gap-1 justify-end shrink-0">
            {surface.badges.map((badge) => (
              <Badge
                key={badge}
                variant="secondary"
                className={`text-[10px] px-1.5 py-0 h-5 ${
                  isCrisis
                    ? "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                    : "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                }`}
              >
                {badge}
              </Badge>
            ))}
          </div>
        )}
      </div>

      {surface.metrics && surface.metrics.length > 0 && (
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
          {surface.metrics.map((metric) => (
            <div
              key={metric.label}
              className={`rounded-xl border px-2.5 py-1.5 ${
                TONE_CLASSES[metric.tone || "neutral"]
              }`}
            >
              <div className="text-[10px] opacity-80 truncate">{metric.label}</div>
              <div className="text-xs font-bold truncate">{metric.value}</div>
            </div>
          ))}
        </div>
      )}

      {surface.actions && surface.actions.length > 0 && (
        <div className="flex flex-wrap gap-2 pt-0.5">
          {surface.actions.map((action) => (
            <Button
              key={action.id}
              type="button"
              size="sm"
              variant={action.primary ? "default" : "outline"}
              onClick={() => onAction(action)}
              className={`h-8 text-[11px] rounded-xl gap-1.5 px-3 ${
                action.primary
                  ? isCrisis
                    ? "bg-rose-600 hover:bg-rose-700 text-white"
                    : "bg-[#236B54] hover:bg-[#1a5240] text-white"
                  : "border-emerald-600/30 hover:bg-emerald-500/10"
              }`}
            >
              <ActionIcon actionType={action.actionType} />
              <span>{action.label}</span>
            </Button>
          ))}
        </div>
      )}
    </div>
  );
}
