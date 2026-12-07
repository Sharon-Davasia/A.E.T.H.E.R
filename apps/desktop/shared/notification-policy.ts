/**
 * Notification and focus policy for the ambient desktop (Work Package G).
 *
 * Mirrors `aether.voice.notifications`: SILENT / NORMAL / IMPORTANT /
 * CRITICAL with explicit Do Not Disturb and quiet mode.  Fullscreen or
 * meeting-aware suppression uses only trusted, consented observations;
 * unknown context behaves conservatively (queue or visual-only).  Delivery
 * never grants task authority.
 */

import type { NotificationLevel } from './voice.js';

export type NotificationPresentation = 'AUDIO' | 'VISUAL' | 'QUEUED' | 'SUPPRESSED';

export interface FocusObservationView {
  consent: boolean;
  fullscreen: boolean | null;
  meetingLikely: boolean | null;
  certainty: 'observed' | 'uncertain' | 'unknown';
}

export interface NotificationRequestView {
  level: NotificationLevel;
  title: string;
  body: string;
  dedupeKey: string;
  createdAt: number;
  expiresAt: number;
}

export interface NotificationDecisionView {
  level: NotificationLevel;
  presentation: NotificationPresentation;
  reason: string;
}

function trustedFocus(focus: FocusObservationView | null | undefined): boolean {
  return !!focus && focus.consent && focus.certainty === 'observed';
}

export class NotificationPolicyView {
  private dnd = false;
  private quiet = false;
  private readonly queue: NotificationRequestView[] = [];
  private readonly delivered = new Set<string>();

  constructor(private readonly maxQueue = 32) {}

  get dndEnabled(): boolean {
    return this.dnd;
  }

  get quietEnabled(): boolean {
    return this.quiet;
  }

  get queuedCount(): number {
    return this.queue.length;
  }

  setDoNotDisturb(enabled: boolean): void {
    this.dnd = enabled;
  }

  setQuietMode(enabled: boolean): void {
    this.quiet = enabled;
  }

  decide(
    request: NotificationRequestView,
    focus?: FocusObservationView | null,
    now: number = Date.now(),
  ): NotificationDecisionView {
    if (request.title.length < 1 || request.title.length > 200) {
      throw new Error('notification title outside bounds');
    }
    if (now >= request.expiresAt) {
      return this.record(request, 'SUPPRESSED', 'notification expired before delivery');
    }
    if (this.delivered.has(request.dedupeKey)) {
      return this.record(request, 'SUPPRESSED', 'duplicate notification');
    }
    if (request.level === 'CRITICAL') {
      // Critical approval requests remain visually accessible even in DND;
      // speech is withheld while DND/quiet is active.
      const presentation: NotificationPresentation =
        this.dnd || this.quiet ? 'VISUAL' : 'AUDIO';
      return this.finish(request, presentation, 'critical notifications stay visible');
    }
    if (this.dnd) {
      return this.queueOrVisual(request, 'do-not-disturb is active');
    }
    const suppressedByContext = this.contextSuppresses(focus);
    if (request.level === 'SILENT') {
      return this.finish(request, 'VISUAL', 'silent level is visual-only');
    }
    if (this.quiet || suppressedByContext) {
      const reason = this.quiet
        ? 'quiet mode active'
        : 'fullscreen or meeting context suppresses audio';
      return this.queueOrVisual(request, reason);
    }
    return this.finish(request, 'AUDIO', 'normal delivery');
  }

  drainQueue(now: number = Date.now()): NotificationRequestView[] {
    const live = this.queue.filter((request) => now < request.expiresAt);
    this.queue.length = 0;
    return live;
  }

  cancel(dedupeKey: string): boolean {
    const before = this.queue.length;
    const kept = this.queue.filter((request) => request.dedupeKey !== dedupeKey);
    this.queue.length = 0;
    this.queue.push(...kept);
    return kept.length !== before;
  }

  private contextSuppresses(focus: FocusObservationView | null | undefined): boolean {
    if (!trustedFocus(focus)) return true; // unknown context: conservative
    if (focus?.fullscreen === true) return true;
    return focus?.meetingLikely === true;
  }

  private queueOrVisual(
    request: NotificationRequestView,
    reason: string,
  ): NotificationDecisionView {
    if (request.level === 'SILENT' || request.level === 'NORMAL') {
      if (this.queue.length >= this.maxQueue) {
        return this.finish(request, 'SUPPRESSED', 'bounded queue exhausted; low-priority event dropped');
      }
      this.queue.push(request);
      return this.finish(request, 'QUEUED', reason);
    }
    return this.finish(request, 'VISUAL', reason);
  }

  private finish(
    request: NotificationRequestView,
    presentation: NotificationPresentation,
    reason: string,
  ): NotificationDecisionView {
    return this.record(request, presentation, reason);
  }

  private record(
    request: NotificationRequestView,
    presentation: NotificationPresentation,
    reason: string,
  ): NotificationDecisionView {
    if (presentation !== 'SUPPRESSED') this.delivered.add(request.dedupeKey);
    return { level: request.level, presentation, reason };
  }
}
