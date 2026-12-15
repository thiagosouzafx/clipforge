import React, {useEffect} from 'react';
import {cancelRender, continueRender, delayRender, Easing, interpolate, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import type {OpeningHook} from './types';
import {useWidescreenFont} from './styles/captionPreset';
import {fontSrc} from './fontSrc';

const OPTIONS = {
  podcast: {accent: '#ff9b42', label: '#ff7050', background: 'linear-gradient(90deg, rgba(19,16,18,.92), rgba(19,16,18,.62) 78%, transparent)', motion: 'rise', top: 1190},
  impacto: {accent: '#ffe57a', label: '#ffe57a', background: 'linear-gradient(112deg, #761d28, #391420 84%)', motion: 'slide', top: 1200},
  editorial: {accent: '#b8e5e3', label: '#b8e5e3', background: 'linear-gradient(90deg, rgba(9,33,39,.96), rgba(9,33,39,.75))', motion: 'wipe', top: 1190},
  minimal: {accent: '#fff8ed', label: '#ded7c8', background: 'transparent', motion: 'fade', top: 1210},
} as const;

let blackFont: Promise<FontFace> | undefined;

function useHookBlackFont(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const handle = delayRender('Carregando Widescreen Ex Black do hook');
    blackFont ??= new FontFace('ClipForge Widescreen Black', fontSrc('ivpcast/Widescreen-Ex-Black.ttf')).load();
    blackFont.then((font) => {
      document.fonts.add(font);
      continueRender(handle);
    }).catch(cancelRender);
  }, [enabled]);
}

export function hookTiming(fps: number, duration: number) {
  const exitFrames = Math.max(1, Math.round(.34 * fps));
  const end = Math.min(duration - 1, Math.round(8 * fps) + exitFrames);
  return {exitStart: Math.max(0, end - exitFrames), end};
}

export function hookVisible(frame: number, fps: number, duration: number) {
  return frame < hookTiming(fps, duration).end;
}

export const OpeningHookOverlay: React.FC<{hook: OpeningHook}> = ({hook}) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  useWidescreenFont();
  useHookBlackFont(hook.model === 'podcast' || hook.model === 'impacto');
  const {exitStart, end} = hookTiming(fps, durationInFrames);
  if (frame >= end) return null;

  const model = OPTIONS[hook.model];
  const centered = hook.model === 'minimal';
  const accent = hook.accentLine ?? hook.lines.length - 1;
  const progress = (from: number, to: number) => interpolate(frame, [from * fps, to * fps], [0, 1], {
    extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.out(Easing.cubic),
  });
  const exit = interpolate(frame, [exitStart, end], [0, 1], {
    extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.inOut(Easing.ease),
  });
  const reveal = (start: number, finish: number): React.CSSProperties => {
    const enter = progress(start, finish);
    if (model.motion === 'slide') return {opacity: enter, transform: `translateX(${(1 - enter) * -64}px)`};
    if (model.motion === 'wipe') return {clipPath: `inset(0 ${(1 - enter) * 100}% 0 0)`};
    return {opacity: enter, transform: `translateY(${(1 - enter) * (centered ? 12 : 24)}px)`};
  };
  const label = hook.label ?? (hook.model === 'podcast' ? 'PODCAST' : undefined);
  const family = hook.model === 'podcast' || hook.model === 'impacto' ? 'ClipForge Widescreen Black' : 'Widescreen Ex SemiBold';

  return <div style={{position: 'absolute', left: 80, right: 125, top: model.top, zIndex: 100, pointerEvents: 'none',
    opacity: 1 - exit, transform: model.motion === 'slide' ? `translateX(${-28 * exit}px)` : `translateY(${12 * exit}px)`}}>
    <div style={{position: 'relative', width: 830, maxWidth: '100%', padding: '20px 27px 23px', boxSizing: 'border-box',
      overflow: 'hidden', textAlign: centered ? 'center' : 'left'}}>
      <div style={{position: 'absolute', inset: 0, background: model.background,
        transformOrigin: centered ? 'center' : 'left', transform: `scaleX(${progress(0, .5)})`}} />
      {!centered && <div style={{position: 'absolute', left: 0, top: 0,
        ...(model.motion === 'wipe' ? {right: 0, height: 4, transform: `scaleX(${progress(0, .4)})`} :
          {bottom: 0, width: 6, transform: `scaleY(${progress(1 / 30, .4)})`}),
        transformOrigin: 'top left', background: model.label}} />}
      {label && <div style={{position: 'relative', overflow: 'hidden'}}><div style={{fontFamily: 'Widescreen Ex SemiBold',
        color: model.label, fontSize: 22, letterSpacing: 3, marginBottom: 13, textTransform: 'uppercase', ...reveal(7 / 30, 20 / 30)}}>{label}</div></div>}
      {hook.lines.map((line, index) => <div key={index} style={{position: 'relative', overflow: 'hidden'}}>
        <div style={{fontFamily: family, lineHeight: 1.03, letterSpacing: -1.6, textTransform: 'uppercase',
          color: index === accent ? model.accent : '#fff8ed', whiteSpace: 'nowrap',
          fontSize: Math.min(hook.lines.length > 2 ? 64 : index === accent ? 86 : 58, Math.floor(800 / line.length)),
          ...reveal((11 + index * 5) / 30, (24 + index * 7) / 30)}}>{line}</div>
      </div>)}
    </div>
  </div>;
};
