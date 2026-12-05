import React from 'react';
import {AbsoluteFill, interpolate, OffthreadVideo, Sequence, staticFile, useCurrentFrame} from 'remotion';
import type {BehindPersonMatteOverlay, ClipReviewProps, EditStyle} from './types';
import {useWidescreenFont} from './styles/captionPreset';

export const treatments = {
  virada: {name: 'Virada', color: '#ff784e', zoom: .085},
  evidencia: {name: 'Evidência', color: '#bdf0ce', zoom: .025},
  dialogo: {name: 'Réplica', color: '#a5bdff', zoom: .045},
  relato: {name: 'Relato', color: '#ffd8a2', zoom: .035},
  cadencia: {name: 'Cadência', color: '#ffe050', zoom: .06},
} as const;

export function currentCue(edit: EditStyle, frame: number) {
  return edit.cues.find(cue => frame >= cue.startFrame && frame < cue.endFrame);
}

// Zoom only the picture. Subtitles and the approved hook keep their original size.
export function pictureMotion(edit: EditStyle | undefined, frame: number): React.CSSProperties {
  if (!edit) return {};
  const cue = currentCue(edit, frame);
  if (!cue) return {};
  const t = (frame - cue.startFrame) / (cue.endFrame - cue.startFrame);
  const envelope = edit.style === 'virada' ? 1 - t : Math.sin(Math.PI * t);
  return {transform: 'scale(' + (1 + treatments[edit.style].zoom * envelope) + ')'};
}

export const EditAccent: React.FC<{edit: EditStyle; mattingOverlays?: BehindPersonMatteOverlay[]}> = ({edit, mattingOverlays}) => {
  const frame = useCurrentFrame();
  const cue = currentCue(edit, frame);
  if (!cue) return null;
  const activeOverlay = mattingOverlays?.find((ov) => frame >= ov.startFrame && frame < ov.endFrame);
  const behindActive = Boolean(cue.behindPerson) && Boolean(activeOverlay && !activeOverlay.fallback && activeOverlay.matteSrc);
  const t = (frame - cue.startFrame) / (cue.endFrame - cue.startFrame);
  const enter = Math.min(1, t * 6);
  const {color} = treatments[edit.style];
  const common: React.CSSProperties = behindActive
    ? {
        position: 'absolute', left: 42, right: 42, top: '14%', zIndex: 45,
        color: '#fff', font: '900 84px "Widescreen Ex SemiBold", system-ui, sans-serif',
        lineHeight: 0.96, textAlign: 'center', letterSpacing: '-0.02em', textTransform: 'uppercase',
        textShadow: '0 6px 28px rgba(0,0,0,0.55)',
        opacity: Math.min(1, (1 - t) * 8), pointerEvents: 'none',
      }
    : {
        position: 'absolute', left: 75, right: 100, top: '46%', zIndex: 45,
        color: '#fff', font: 'bold 54px system-ui', lineHeight: 1.12, textShadow: '0 2px 9px #111',
        opacity: Math.min(1, (1 - t) * 8), pointerEvents: 'none',
      };
  let style: React.CSSProperties;
  if (behindActive) {
    switch (edit.style) {
      case 'virada':
        style = {color, borderTop: '8px solid ' + color, paddingTop: 18, transform: 'translateY(' + (-34 * (1 - enter)) + 'px)'};
        break;
      case 'evidencia':
        style = {background: color, color: '#0b1c15', textShadow: 'none', padding: '22px 32px', borderRadius: 10, clipPath: 'inset(0 ' + 100 * (1 - enter) + '% 0 0)'};
        break;
      case 'dialogo':
        style = {color, borderBottom: '8px solid ' + color, paddingBottom: 14, transform: 'translateY(' + 28 * (1 - enter) + 'px)'};
        break;
      case 'relato':
        style = {fontFamily: 'Georgia, serif', fontStyle: 'italic', color, opacity: Math.min(enter, (1 - t) * 5)};
        break;
      case 'cadencia':
        style = {color, transform: 'scale(' + interpolate(enter, [0, 1], [0.92, 1]) + ')'};
        break;
    }
  } else {
    switch (edit.style) {
      case 'virada': style = {borderLeft: '12px solid ' + color, paddingLeft: 24, transform: 'translateX(' + (-50*(1-enter)) + 'px)'}; break;
      case 'evidencia': style = {background: color, color: '#13251e', textShadow: 'none', padding: '18px 28px', clipPath: 'inset(0 '+100*(1-enter)+'% 0 0)'}; break;
      case 'dialogo': style = {textAlign: edit.cues.indexOf(cue)%2 ? 'right' : 'left', borderBottom: '5px solid '+color, transform: 'translateY('+24*(1-enter)+'px)'}; break;
      case 'relato': style = {fontFamily: 'Georgia, serif', fontStyle: 'italic', color, opacity: Math.min(enter, (1-t)*5)}; break;
      case 'cadencia': style = {fontWeight: 900, textTransform: 'uppercase', color, transform: 'scale('+interpolate(enter,[0,1],[.93,1])+')', transformOrigin: 'left center'}; break;
    }
  }
  return <div style={{...common,...style}}>{cue.text}</div>;
};

// A source cutaway replaces the picture during the cue while the continuous voice plays.
export const Cutaway: React.FC<{props: ClipReviewProps}> = ({props}) => {
  const frame = useCurrentFrame();
  const cue = props.editStyle && currentCue(props.editStyle, frame);
  if (cue?.cutawayFrame === undefined) return null;
  const offset = Math.round((props.inPointSeconds - props.proxyHeadroomStart) * 30);
  return <Sequence from={cue.startFrame} durationInFrames={cue.endFrame-cue.startFrame}
    style={{background:'#10151b',zIndex:20,alignItems:'center',justifyContent:'center'}}>
    <OffthreadVideo src={staticFile(props.videoSrc)} muted trimBefore={offset+cue.cutawayFrame}
      style={{width:'100%',height:'100%',objectFit:'contain'}}/>
  </Sequence>;
};

// Recorte seletivo 'Atrás da Pessoa': desenha apenas a pessoa recortada acima de EditAccent (zIndex 48).
export const ForegroundMatteLayer: React.FC<{
  overlays?: BehindPersonMatteOverlay[];
  innerStyle: React.CSSProperties;
  outerStyle?: React.CSSProperties;
  outerClipStyle?: React.CSSProperties;
  objectFit?: React.CSSProperties['objectFit'];
}> = ({overlays, innerStyle, outerStyle, outerClipStyle, objectFit = 'fill'}) => {
  if (!overlays || overlays.length === 0) return null;
  const valid = overlays.filter((ov) => !ov.fallback && ov.matteSrc);
  if (valid.length === 0) return null;

  return (
    <>
      {valid.map((ov) => {
        const dur = Math.max(1, ov.endFrame - ov.startFrame);
        return (
          <Sequence
            key={`${ov.cueIndex}-${ov.startFrame}`}
            from={ov.startFrame}
            durationInFrames={dur}
            style={{
              zIndex: 48,
              pointerEvents: 'none',
              overflow: 'hidden',
              ...(outerClipStyle ?? {}),
            }}
          >
            <AbsoluteFill
              style={{
                overflow: 'hidden',
                ...(outerStyle ?? {}),
              }}
            >
              <div style={innerStyle}>
                <OffthreadVideo
                  src={staticFile(ov.matteSrc!)}
                  transparent
                  muted
                  style={{width: '100%', height: '100%', objectFit}}
                />
              </div>
            </AbsoluteFill>
          </Sequence>
        );
      })}
    </>
  );
};

// Only frame zero is the poster. The original audio runs underneath without an offset.
export const Cover: React.FC<{props: ClipReviewProps}> = ({props}) => {
  useWidescreenFont();
  const hook = props.openingHook!;
  const offset = Math.round((props.inPointSeconds-props.proxyHeadroomStart)*30) + (props.coverFrame ?? 0);
  const color = {podcast:'#ff9b42',impacto:'#ffe57a',editorial:'#b8e5e3',minimal:'#fff8ed'}[hook.model];
  // A full source frame and all text fit within y=285..1635 (central 1080x1350).
  return <AbsoluteFill style={{background:'#10151b',color:'#fff',zIndex:150}}>
    <div style={{position:'absolute',top:380,width:'100%',height:608}}>
      <OffthreadVideo src={staticFile(props.videoSrc)} trimBefore={offset} muted style={{width:'100%',height:'100%',objectFit:'contain'}}/>
    </div>
    <div style={{position:'absolute',top:1035,left:76,right:76,fontFamily:'Widescreen Ex SemiBold',textTransform:'uppercase',lineHeight:1.12}}>
      <div style={{width:95,height:8,marginBottom:28,background:color}}/>
      {hook.lines.map((line,i)=><div key={i} style={{fontSize:Math.min(82,Math.floor(850/line.length)),color:i===(hook.accentLine??hook.lines.length-1)?color:'#fff'}}>{line}</div>)}
    </div>
  </AbsoluteFill>;
};
