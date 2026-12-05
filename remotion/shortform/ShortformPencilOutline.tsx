import React from "react";
import { Easing, interpolate, useCurrentFrame } from "remotion";

export interface ShortformPencilOutlineProps {
  elapsedFrames?: number;
  durationFrames?: number;
  color?: string;
}

/** Contorno orgânico desenhado à mão via SVG strokeDashoffset para destacar palavra editorial no ClipForge. */
export const ShortformPencilOutline: React.FC<ShortformPencilOutlineProps> = ({
  elapsedFrames,
  durationFrames = 14,
  color = "#39E508",
}) => {
  const frame = useCurrentFrame();
  const rel = elapsedFrames ?? frame;
  const progress = interpolate(rel, [0, Math.max(4, durationFrames)], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.bezier(0.22, 1, 0.36, 1),
  });
  const pathLength = 380;
  const dashOffset = pathLength * (1 - progress);
  const opacity = interpolate(rel, [-1, 2], [0, 0.96], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <svg
      viewBox="0 0 124 48"
      preserveAspectRatio="none"
      style={{
        position: "absolute",
        left: "-12%",
        top: "-16%",
        width: "124%",
        height: "132%",
        overflow: "visible",
        pointerEvents: "none",
        opacity,
        zIndex: -1,
      }}
    >
      <path
        d="M 8,24 C 3,9 32,3 62,3 C 98,4 119,12 117,24 C 116,37 90,44 55,43 C 20,42 4,34 6,21 C 9,10 36,5 63,6"
        fill="none"
        stroke={color}
        strokeWidth={4}
        strokeLinecap="round"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
        strokeDasharray={pathLength}
        strokeDashoffset={dashOffset}
      />
    </svg>
  );
};
