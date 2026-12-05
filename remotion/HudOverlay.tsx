import React from "react";
import { formatTimecode } from "./utils";

interface HudOverlayProps {
  clipId: string;
  title: string;
  version: number;
  adjudicatedVerdict: string;
  currentSermonSeconds: number;
  currentClipSeconds: number;
  totalClipDurationSeconds: number;
  currentFrame: number;
  totalFrames: number;
  inPointSeconds: number;
  outPointSeconds: number;
  proxyHeadroomStart: number;
  proxyHeadroomEnd: number;
  showHud: boolean;
  aspectRatio: "16:9" | "9:16";
}

export const HudOverlay: React.FC<HudOverlayProps> = ({
  clipId,
  title,
  version,
  adjudicatedVerdict,
  currentSermonSeconds,
  currentClipSeconds,
  totalClipDurationSeconds,
  currentFrame,
  totalFrames,
  inPointSeconds,
  outPointSeconds,
  proxyHeadroomStart,
  proxyHeadroomEnd,
  showHud,
  aspectRatio,
}) => {
  if (!showHud) {
    return null;
  }

  const isVertical = aspectRatio === "9:16";
  const inHeadroomBounds =
    inPointSeconds >= proxyHeadroomStart && outPointSeconds <= proxyHeadroomEnd;

  return (
    <div
      style={{
        position: "absolute",
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        pointerEvents: "none",
        zIndex: 30,
        fontFamily: "'SF Mono', Consolas, 'Fira Code', Menlo, monospace",
      }}
    >
      {/* Top Header Banner */}
      <div
        style={{
          position: "absolute",
          top: 16,
          left: 16,
          right: 16,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
        }}
      >
        {/* Left: Candidate Info */}
        <div
          style={{
            backgroundColor: "rgba(10, 15, 29, 0.85)",
            backdropFilter: "blur(6px)",
            border: "1px solid rgba(255, 255, 255, 0.15)",
            borderRadius: 8,
            padding: "8px 14px",
            color: "#E2E8F0",
            fontSize: 13,
            lineHeight: 1.4,
            maxWidth: isVertical ? "90%" : "60%",
            boxShadow: "0 4px 12px rgba(0,0,0,0.4)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span
              style={{
                backgroundColor: "#3B82F6",
                color: "#FFFFFF",
                fontSize: 11,
                fontWeight: 700,
                padding: "2px 6px",
                borderRadius: 4,
              }}
            >
              CLIPFORGE
            </span>
            <span style={{ fontWeight: 700, color: "#60A5FA" }}>{clipId}</span>
            <span style={{ color: "#94A3B8" }}>v{version}</span>
            <span
              style={{
                backgroundColor:
                  adjudicatedVerdict === "passa"
                    ? "#065F46"
                    : adjudicatedVerdict === "revisar"
                    ? "#92400E"
                    : "#991B1B",
                color: "#FFFFFF",
                fontSize: 10,
                fontWeight: 700,
                padding: "2px 6px",
                borderRadius: 4,
                textTransform: "uppercase",
              }}
            >
              {adjudicatedVerdict}
            </span>
          </div>
          <div style={{ marginTop: 4, fontSize: 12, color: "#CBD5E1", fontWeight: 500 }}>
            {title}
          </div>
        </div>

        {/* Right: Timecode Display */}
        <div
          style={{
            backgroundColor: "rgba(10, 15, 29, 0.85)",
            backdropFilter: "blur(6px)",
            border: "1px solid rgba(255, 255, 255, 0.15)",
            borderRadius: 8,
            padding: "8px 14px",
            color: "#E2E8F0",
            fontSize: 12,
            lineHeight: 1.4,
            textAlign: "right",
            boxShadow: "0 4px 12px rgba(0,0,0,0.4)",
          }}
        >
          <div style={{ fontSize: 11, color: "#94A3B8" }}>TEMPO NO SERMÃO (FONTE)</div>
          <div
            style={{
              fontSize: 18,
              fontWeight: 800,
              color: "#38BDF8",
              letterSpacing: 1,
            }}
          >
            {formatTimecode(currentSermonSeconds)}
            <span style={{ fontSize: 12, color: "#94A3B8", marginLeft: 4 }}>
              ({currentSermonSeconds.toFixed(2)}s)
            </span>
          </div>
          <div style={{ marginTop: 2, fontSize: 11, color: "#A7F3D0" }}>
            CLIP: {formatTimecode(currentClipSeconds)} / {formatTimecode(totalClipDurationSeconds)} (F: {currentFrame}/{totalFrames})
          </div>
        </div>
      </div>

      {/* Bottom Timeline Bounds Bar */}
      <div
        style={{
          position: "absolute",
          bottom: 16,
          left: 16,
          right: 16,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          backgroundColor: "rgba(10, 15, 29, 0.85)",
          backdropFilter: "blur(6px)",
          border: `1px solid ${inHeadroomBounds ? "rgba(255, 255, 255, 0.15)" : "#EF4444"}`,
          borderRadius: 8,
          padding: "6px 14px",
          color: "#94A3B8",
          fontSize: 11,
        }}
      >
        <div>
          <span style={{ color: "#E2E8F0", fontWeight: 600 }}>IN:</span>{" "}
          <span style={{ color: "#FBBF24", fontWeight: 700 }}>
            {formatTimecode(inPointSeconds)} ({inPointSeconds.toFixed(2)}s)
          </span>
          <span style={{ margin: "0 8px", color: "#64748B" }}>→</span>
          <span style={{ color: "#E2E8F0", fontWeight: 600 }}>OUT:</span>{" "}
          <span style={{ color: "#FBBF24", fontWeight: 700 }}>
            {formatTimecode(outPointSeconds)} ({outPointSeconds.toFixed(2)}s)
          </span>
          <span style={{ margin: "0 8px", color: "#64748B" }}>|</span>
          <span>DURAÇÃO ATIVA:</span>{" "}
          <span style={{ color: "#34D399", fontWeight: 700 }}>
            {(outPointSeconds - inPointSeconds).toFixed(2)}s
          </span>
        </div>

        <div>
          <span>MARGEM PROXY DISPONÍVEL:</span>{" "}
          <span style={{ color: "#38BDF8" }}>
            {proxyHeadroomStart.toFixed(1)}s .. {proxyHeadroomEnd.toFixed(1)}s
          </span>
          <span
            style={{
              marginLeft: 10,
              backgroundColor: "#1E293B",
              color: "#F59E0B",
              padding: "2px 6px",
              borderRadius: 4,
              fontWeight: 700,
              fontSize: 10,
            }}
          >
            DECISÃO: PENDING
          </span>
        </div>
      </div>

      {/* Vertical 9:16 Guide Frame when in 16:9 mode */}
      {!isVertical && (
        <div
          style={{
            position: "absolute",
            top: 0,
            bottom: 0,
            left: "50%",
            transform: "translateX(-50%)",
            width: "56.25vh", // 9/16 aspect ratio in height
            borderLeft: "1px dashed rgba(255, 255, 255, 0.25)",
            borderRight: "1px dashed rgba(255, 255, 255, 0.25)",
            boxShadow: "0 0 0 9999px rgba(0, 0, 0, 0.2)",
            pointerEvents: "none",
          }}
        >
          <div
            style={{
              position: "absolute",
              top: 80,
              left: 8,
              fontSize: 10,
              color: "rgba(255, 255, 255, 0.4)",
            }}
          >
            GUIA VERTICAL 9:16
          </div>
        </div>
      )}
    </div>
  );
};
