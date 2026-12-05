import React from "react";
import { Easing, interpolate } from "remotion";

export interface PencilOutlineProps {
  elapsedFrames: number;
  durationFrames?: number;
  color?: string;
}

/** Traço orgânico desenhado à mão via strokeDashoffset para destacar palavra-chave editorial. */
export const PencilOutline: React.FC<PencilOutlineProps> = ({
  elapsedFrames,
  durationFrames = 14,
  color = "#fb923c",
}) => {
  const progress = interpolate(
    elapsedFrames,
    [0, Math.max(4, durationFrames)],
    [0, 1],
    {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.bezier(0.22, 1, 0.36, 1),
    },
  );

  const pathLength = 360;
  const dashOffset = pathLength * (1 - progress);
  const opacity = interpolate(elapsedFrames, [-1, 2], [0, 0.94], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <svg
      viewBox="0 0 120 46"
      preserveAspectRatio="none"
      style={{
        position: "absolute",
        left: "-13%",
        top: "-17%",
        width: "126%",
        height: "134%",
        overflow: "visible",
        pointerEvents: "none",
        opacity,
        zIndex: -1,
      }}
    >
      <path
        d="M 8,24 C 3,9 32,3 61,3 C 96,4 116,12 115,24 C 114,36 88,43 54,42 C 20,41 4,34 6,21 C 9,10 35,5 62,6"
        fill="none"
        stroke={color}
        strokeWidth={3.4}
        strokeLinecap="round"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
        strokeDasharray={pathLength}
        strokeDashoffset={dashOffset}
      />
    </svg>
  );
};
