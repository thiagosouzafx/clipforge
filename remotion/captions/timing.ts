import { currentCue } from "../EditTreatment";
import { hookTiming } from "../OpeningHook";
import type { EditStyle } from "../types";

export function secondsToFrame(seconds: number, fps: number): number {
  return Math.round(seconds * fps);
}

/** Converte timestamp absoluto na fonte para índice de frame relativo ao início do corte. */
export function sourceSecondsToClipFrame(
  sourceSeconds: number,
  inPointSeconds: number,
  fps: number,
): number {
  return (sourceSeconds - inPointSeconds) * fps;
}

export function isHookOverlayVisible(
  frame: number,
  fps: number,
  durationInFrames: number,
  hasHook: boolean,
): boolean {
  if (!hasHook) {
    return false;
  }
  return frame < hookTiming(fps, durationInFrames).end;
}

export function isEditAccentActive(
  editStyle: EditStyle | undefined,
  frame: number,
): boolean {
  if (!editStyle) {
    return false;
  }
  return Boolean(currentCue(editStyle, frame));
}
