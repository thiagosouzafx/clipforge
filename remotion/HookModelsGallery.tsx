import React from 'react';
import {AbsoluteFill, Composition, Folder} from 'remotion';
import {OpeningHookOverlay} from './OpeningHook';
import {EditAccent, pictureMotion, treatments} from './EditTreatment';
import {Sequence, Video, staticFile, useCurrentFrame} from 'remotion';
import type {EditStyle} from './types';
import type {OpeningHook} from './types';

const models: Record<OpeningHook['model'], string> = {
  podcast: 'Podcast', impacto: 'Impacto', editorial: 'Editorial', minimal: 'Minimal',
};

const HookSample: React.FC<OpeningHook> = (hook) => <AbsoluteFill style={{
  background: 'radial-gradient(ellipse at 35% 35%, #36404c, #151922 62%, #101217)', color: '#f7f4ef',
  fontFamily: 'system-ui',
}}>
  <div style={{position: 'absolute', top: 100, left: 80, fontSize: 26, letterSpacing: 5, color: '#e0c49d'}}>CLIPFORGE / MODELOS DE HOOK</div>
  <div style={{position: 'absolute', top: 550, left: 80, fontSize: 104, fontWeight: 700}}>{models[hook.model]}</div>
  <div style={{position: 'absolute', top: 715, left: 85, fontSize: 27, color: '#ced3d9'}}>Entrada escalonada · saída aos 8 s</div>
  <OpeningHookOverlay hook={hook} />
</AbsoluteFill>;

const samples: Record<EditStyle['style'], string[]> = {
  virada: ['Eu ia desistir.', 'Até que ela voltou.'], evidencia: ['Dez casas.', 'Uma tinha água.'],
  dialogo: ['Você voltou?', 'Eu tinha prometido.'], relato: ['Minha mãe guardou a chave.', 'Por vinte anos.'],
  cadencia: ['Escutar.', 'Responder.'],
};
type Example = {videoSrc: string; trimBefore: number; cues: EditStyle['cues']};
type SampleProps = {style: EditStyle['style']; example?: Example};
const StyleSample: React.FC<SampleProps> = ({style, example}) => {
  const frame = useCurrentFrame();
  const edit = {style, cues:example?.cues ?? samples[style].map((text,i)=>({startFrame:15+i*68,endFrame:73+i*68,text}))};
  return <AbsoluteFill style={{background:'#16202c',color:'#fff',overflow:'hidden'}}>
    <AbsoluteFill style={{background:'radial-gradient(ellipse at 30% 38%, #617688, #111822 75%)',...pictureMotion(edit,frame)}}/>
    {example && <div style={{position:'absolute',top:510,width:'100%',height:608,overflow:'hidden'}}>
      <Video src={staticFile(example.videoSrc)} trimBefore={example.trimBefore}
        style={{width:'100%',height:'100%',objectFit:'contain',...pictureMotion(edit,frame)}}/>
    </div>}
    <div style={{position:'absolute',top:350,left:75,font:'62px Georgia'}}>{treatments[style].name}</div>
    <EditAccent edit={edit}/>
  </AbsoluteFill>;
};
const StyleReel: React.FC<{example?: Example}> = ({example}) => <>{(Object.keys(treatments) as EditStyle['style'][]).map((style,i) =>
  <Sequence key={style} from={i*160} durationInFrames={160}><StyleSample style={style} example={example}/></Sequence>)}</>;
export const HookModelsGallery: React.FC<{example?: Example}> = ({example}) => <><Folder name="Modelos-de-Hook">
  {(Object.keys(models) as OpeningHook['model'][]).map((model) => <Composition
    key={model} id={`modelo-hook-${model}`} component={HookSample} fps={30} width={1080} height={1920}
    durationInFrames={270} defaultProps={{model, lines: ['O QUE MUDOU', 'NAQUELE DIA?'], accentLine: 1, label: 'CLIPFORGE'}}
  />)}
</Folder><Folder name="Estilos-de-Edicao">
  {(Object.keys(treatments) as EditStyle['style'][]).map(style => <Composition key={style} id={`estilo-${style}`}
    component={StyleSample} defaultProps={{style,example}} width={1080} height={1920} fps={30} durationInFrames={160}/>)}
  <Composition id="amostra-cinco-estilos" component={StyleReel} defaultProps={{example}} width={1080} height={1920} fps={30} durationInFrames={800}/>
</Folder></>;
