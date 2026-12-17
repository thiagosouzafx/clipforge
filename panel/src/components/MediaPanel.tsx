import { useEffect, useRef, useState } from "react";
import { ImagePlus, Music, Pause, Play, RefreshCw, Search, Trash2, Upload, Volume2 } from "lucide-react";
import { api, fmtTime, type Clip, type ClipImage, type ImageCandidate, type ImageLayout, type ImageSource, type SoundtrackCfg, type SoundtrackItem, type TransitionEffect, type TransitionPoint, type TransitionsCfg } from "../api";
import { cn, isOut } from "../lib";
import { Button } from "./ui/button";
import { Row, Segmented, Slider } from "./TextPanel";

export interface MediaHandlers {
  /** Segundo atual da prévia (tempo do corte). */
  now: () => number;
  seek: (sec: number) => void;
  onAddImage: (body: { item?: ImageCandidate; upload?: { name: string; data: string }; at: number; dur: number; layout: ImageLayout; query?: string }) => void;
  onImageEdit: (image: string, patch: { layout?: ImageLayout; dur?: number; remove?: boolean }) => void;
  onCredit: (on: boolean) => void;
  onTransitions: (patch: Partial<Omit<TransitionsCfg, "at">> & { at?: Partial<TransitionsCfg["at"]> }) => void;
  onMark: (at: number, remove?: boolean) => void;
  /** Transições calculadas da prévia atual (marcadas e automáticas). */
  points: () => TransitionPoint[];
  onSoundtrack: (patch: Partial<Pick<SoundtrackCfg, "enabled" | "offset" | "volume">> & { track?: string }) => void;
}

/** Inspector · Trilha sonora: escolha manual da biblioteca da máquina, volume e posição (arraste na linha do tempo). */
export function SoundtrackPanel({ clip, busy, handlers }: { clip: Clip; busy: boolean; handlers: MediaHandlers }) {
  const [lib, setLib] = useState<{ tracks: SoundtrackItem[]; folders: string[]; error?: string } | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const st = clip.soundtrack ?? null;
  const on = Boolean(st?.enabled && st.file);
  const lock = locked(clip, busy);
  const [vol, setVol] = useState(st?.volume ?? 12);
  useEffect(() => setVol(st?.volume ?? 12), [st?.volume, clip.id]);
  const load = () =>
    api
      .soundtracks()
      .then(setLib)
      .catch((e: Error) => setLib({ tracks: [], folders: [], error: e.message }));
  useEffect(() => {
    void load();
    return () => audio.current?.pause();
  }, []);
  const listen = (t: SoundtrackItem) => {
    audio.current?.pause();
    if (playing === t.id) return setPlaying(null);
    const a = new Audio(`/soundtracks/${encodeURIComponent(t.id)}`);
    a.volume = 0.6;
    a.onended = () => setPlaying(null);
    void a.play().catch(() => setPlaying(null));
    audio.current = a;
    setPlaying(t.id);
  };
  const tracks = lib?.tracks ?? [];
  return (
    <div className="space-y-2.5">
      <label className="flex cursor-pointer items-center gap-2 text-[12px] text-fg">
        <input
          type="checkbox"
          className="accent-[#F5A524]"
          disabled={lock || !st?.file}
          checked={on}
          onChange={(e) => handlers.onSoundtrack({ enabled: e.target.checked })}
        />
        {st?.file ? (on ? "Trilha ligada neste corte" : "Trilha desligada neste corte") : "Escolha uma trilha abaixo para ligar"}
      </label>
      <div className="max-h-48 space-y-0.5 overflow-y-auto rounded-[6px] border border-border p-1">
        {lib === null && <p className="px-1 py-1 text-[12px] text-muted">Carregando trilhas…</p>}
        {lib !== null && !tracks.length && (
          <div className="space-y-1 px-1 py-1 text-[12px] text-muted">
            <p>{lib.error ?? "Nenhuma trilha nesta máquina."} Ponha arquivos MP3, WAV, M4A, OGG ou AAC em:</p>
            {(lib.folders.length ? lib.folders : ["~/.clipforge/trilhas"]).map((f) => (
              <p key={f} className="break-all font-mono text-[11px] text-fg">
                {f}
              </p>
            ))}
          </div>
        )}
        {tracks.map((t) => {
          const sel = st?.track === t.id;
          return (
            <div key={t.id} className={cn("flex items-center gap-1.5 rounded-[5px] px-1 py-0.5", sel ? "bg-accent/15" : "hover:bg-surface-2")}>
              <button onClick={() => listen(t)} className="text-muted hover:text-fg" title="Ouvir" aria-label={`Ouvir ${t.name}`}>
                {playing === t.id ? <Pause className="size-3.5" /> : <Play className="size-3.5" />}
              </button>
              <button
                disabled={lock}
                onClick={() => (sel ? !on && handlers.onSoundtrack({ enabled: true }) : handlers.onSoundtrack({ track: t.id }))}
                className={cn("min-w-0 flex-1 truncate text-left text-[12px]", sel ? "text-accent" : "text-fg")}
                title={sel ? "Trilha deste corte" : "Usar esta trilha neste corte"}
              >
                {t.name}
              </button>
              <span className="text-[11px] tabular-nums text-muted">{t.duration ? fmtTime(t.duration) : ""}</span>
            </div>
          );
        })}
      </div>
      <div className="flex items-center gap-1.5">
        <Button size="sm" variant="ghost" onClick={() => void load()} title="Ler a pasta de trilhas de novo">
          <RefreshCw className="size-3.5" /> Atualizar lista
        </Button>
      </div>
      {st?.file && (
        <>
          <Slider
            label="Volume"
            value={vol}
            min={0}
            max={60}
            step={1}
            fmt={(v) => `${v}%`}
            disabled={lock || !on}
            onChange={setVol}
            onCommit={() => vol !== st.volume && handlers.onSoundtrack({ volume: vol })}
          />
          <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-muted">
            <Music className="size-3.5" />
            <span>
              O corte começa em <span className="tabular-nums text-fg">{fmtTime(st.offset ?? 0)}</span> da trilha. Arraste a faixa da trilha
              na linha do tempo para escolher o trecho.
            </span>
            {(st.offset ?? 0) > 0 && (
              <Button size="sm" variant="ghost" disabled={lock || !on} onClick={() => handlers.onSoundtrack({ offset: 0 })}>
                Voltar ao início
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  );
}

const LAYOUTS: { id: ImageLayout; label: string; title: string }[] = [
  { id: "top", label: "Em cima", title: "Imagem na faixa de cima; a pessoa desce para a parte de baixo" },
  { id: "bottom", label: "Embaixo", title: "Imagem na faixa de baixo; a pessoa sobe e a legenda fica na emenda" },
  { id: "full", label: "Tela cheia", title: "A imagem cobre o quadro todo (a voz continua)" },
];

const DEFAULT_SOURCES: ImageSource[] = [
  { id: "wikimedia", name: "Wikimedia Commons", ready: true, needs: [] },
  { id: "openverse", name: "Openverse", ready: true, needs: [] },
  { id: "archive", name: "Internet Archive", ready: true, needs: [] },
  { id: "unsplash", name: "Unsplash", ready: false, needs: ["UNSPLASH_ACCESS_KEY"] },
  { id: "pexels", name: "Pexels", ready: false, needs: ["PEXELS_API_KEY"] },
  { id: "google", name: "Google Imagens", ready: false, needs: ["GOOGLE_API_KEY", "GOOGLE_CSE_ID"] },
];

const locked = (clip: Clip, busy: boolean) => busy || isOut(clip.status) || clip.status === "renderizado";

/** Inspector · Imagens: busca na internet (ou envio do computador) e janelas de tela dividida no cursor. */
export function ImagesPanel({ clip, busy, handlers }: { clip: Clip; busy: boolean; handlers: MediaHandlers }) {
  const [q, setQ] = useState("");
  const [sources, setSources] = useState<ImageSource[]>(DEFAULT_SOURCES);
  const [use, setUse] = useState<string[]>(["wikimedia", "openverse", "archive"]);
  const [items, setItems] = useState<ImageCandidate[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [searching, setSearching] = useState(false);
  const [pick, setPick] = useState<ImageCandidate | null>(null);
  const [layout, setLayout] = useState<ImageLayout>("top");
  const [dur, setDur] = useState(3);
  const file = useRef<HTMLInputElement>(null);
  const lock = locked(clip, busy);
  const images = clip.images ?? [];
  const creditOn = clip.style.elements?.imageCredit !== false;

  const search = async () => {
    if (!q.trim() || searching) return;
    setSearching(true);
    setPick(null);
    try {
      const res = await api.searchImages(q.trim(), use);
      setItems(res.items);
      setErrors(res.errors);
      if (res.sources?.length) setSources(res.sources);
    } catch (err) {
      setItems([]);
      setErrors({ busca: (err as Error).message });
    } finally {
      setSearching(false);
    }
  };

  const upload = (f: File | undefined) => {
    if (!f) return;
    const r = new FileReader();
    r.onload = () => handlers.onAddImage({ upload: { name: f.name, data: String(r.result) }, at: handlers.now(), dur, layout });
    r.readAsDataURL(f);
  };

  return (
    <div className="space-y-2.5">
      <p className="text-[12px] text-muted">
        Divide a tela com uma imagem por alguns segundos, como na edvid. Use em alguns cortes, não em todos.
      </p>
      <form
        className="flex gap-1.5"
        onSubmit={(e) => {
          e.preventDefault();
          void search();
        }}
      >
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="O que mostrar? Ex.: Jerusalém antiga"
          className="h-7 min-w-0 flex-1 rounded-[6px] border border-border bg-bg px-2 text-[12px] text-fg placeholder:text-muted"
        />
        <Button size="sm" type="submit" disabled={searching || !q.trim()} title="Buscar nas fontes marcadas">
          <Search className="size-3.5" />
          {searching ? "Buscando…" : "Buscar"}
        </Button>
      </form>
      <div className="flex flex-wrap gap-1">
        {sources.map((s) => {
          const on = use.includes(s.id);
          return (
            <button
              key={s.id}
              disabled={!s.ready}
              title={s.ready ? s.name : `Precisa de ${s.needs.join(" e ")} no arquivo .env do ClipForge`}
              onClick={() => setUse(on ? use.filter((x) => x !== s.id) : [...use, s.id])}
              className={cn(
                "h-6 rounded-full border px-2 text-[11px] disabled:cursor-not-allowed disabled:opacity-40",
                on && s.ready ? "border-accent text-fg" : "border-border text-muted hover:text-fg",
              )}
            >
              {s.name}
            </button>
          );
        })}
      </div>
      {Object.keys(errors).length > 0 && (
        <p className="text-[11px] text-muted">
          {Object.entries(errors)
            .map(([k, v]) => `${sources.find((s) => s.id === k)?.name ?? k}: ${v}`)
            .join(" · ")}
        </p>
      )}
      {items.length > 0 && (
        <div className="grid max-h-64 grid-cols-3 gap-1 overflow-y-auto">
          {items.map((it, i) => (
            <button
              key={`${it.url}-${i}`}
              onClick={() => setPick(it)}
              title={`${it.credit ?? ""} · ${it.license ?? ""}`}
              className={cn("relative aspect-square overflow-hidden rounded-[4px] border", pick === it ? "border-accent ring-1 ring-accent" : "border-border")}
            >
              <img src={it.thumb} alt="" loading="lazy" className="size-full object-cover" referrerPolicy="no-referrer" />
              <span className="absolute inset-x-0 bottom-0 truncate bg-black/60 px-1 text-[9px] text-white">{it.source}</span>
            </button>
          ))}
        </div>
      )}
      {!searching && q && items.length === 0 && Object.keys(errors).length === 0 && (
        <p className="text-[12px] text-muted">Busque para ver as imagens.</p>
      )}
      <Row label="Posição">
        <Segmented value={layout} options={LAYOUTS} disabled={lock} onChange={setLayout} />
      </Row>
      <Slider label="Duração" value={dur} min={1} max={10} step={0.5} fmt={(v) => `${v.toFixed(1).replace(".", ",")} s`} disabled={lock} onChange={setDur} onCommit={() => undefined} />
      <div className="flex gap-1.5">
        <Button
          size="sm"
          variant="primary"
          disabled={lock || !pick}
          onClick={() => pick && handlers.onAddImage({ item: pick, at: handlers.now(), dur, layout, query: q.trim() })}
          title="Baixa a imagem e coloca a partir do ponto atual da prévia"
        >
          <ImagePlus className="size-3.5" />
          Colocar no cursor
        </Button>
        <Button size="sm" disabled={lock} onClick={() => file.current?.click()} title="Usar uma imagem do seu computador">
          <Upload className="size-3.5" />
          Do computador
        </Button>
        <input ref={file} type="file" accept="image/*" className="hidden" onChange={(e) => upload(e.target.files?.[0] ?? undefined)} />
      </div>
      {images.length > 0 && (
        <div className="space-y-1.5 border-t border-border pt-2">
          {images.map((im) => (
            <PlacedImage key={im.id} im={im} lock={lock} handlers={handlers} />
          ))}
          <label className="flex cursor-pointer items-center gap-2 text-[12px] text-fg">
            <input type="checkbox" className="accent-[#F5A524]" disabled={lock} checked={creditOn} onChange={(e) => handlers.onCredit(e.target.checked)} />
            Mostrar o crédito da imagem no vídeo
          </label>
        </div>
      )}
    </div>
  );
}

function PlacedImage({ im, lock, handlers }: { im: ClipImage; lock: boolean; handlers: MediaHandlers }) {
  const len = im.start != null && im.end != null ? im.end - im.start : 3;
  return (
    <div className="flex items-center gap-2 text-[12px]">
      <button onClick={() => im.start != null && handlers.seek(im.start)} className="size-10 shrink-0 overflow-hidden rounded-[4px] border border-border" title="Ir para a imagem">
        <img src={`/${im.src}`} alt="" className="size-full object-cover" />
      </button>
      <div className="min-w-0 flex-1">
        <div className="tabular-nums text-fg">
          {im.start == null ? "fora do corte" : `${fmtTime(im.start, false)} · ${len.toFixed(1).replace(".", ",")} s`}
        </div>
        <div className="truncate text-muted" title={im.page || undefined}>
          {im.credit || im.origin || "imagem"} {im.license ? `· ${im.license}` : ""}
        </div>
      </div>
      <select
        value={im.layout}
        disabled={lock}
        onChange={(e) => handlers.onImageEdit(im.id, { layout: e.target.value as ImageLayout })}
        className="h-7 rounded-[6px] border border-border bg-bg px-1 text-[11px] text-fg"
      >
        {LAYOUTS.map((l) => (
          <option key={l.id} value={l.id}>
            {l.label}
          </option>
        ))}
      </select>
      <button
        disabled={lock}
        onClick={() => handlers.onImageEdit(im.id, { remove: true })}
        className="text-muted hover:text-discarded disabled:opacity-40"
        aria-label="Tirar a imagem"
        title="Tirar a imagem"
      >
        <Trash2 className="size-3.5" />
      </button>
    </div>
  );
}

const EFFECTS: { id: TransitionEffect; label: string; title: string }[] = [
  { id: "off", label: "Sem", title: "Corte seco" },
  { id: "flash", label: "Flash", title: "Clarão branco com desfoque, puxando o corte 2 quadros antes (edvid)" },
  { id: "whip", label: "Chicote", title: "Passa para o lado com desfoque de movimento" },
  { id: "zoom", label: "Zoom", title: "Aproxima rápido na saída e volta na entrada (soco)" },
  { id: "glitch", label: "Glitch", title: "Tremida com cor e faixas digitais" },
  { id: "fade", label: "Preto", title: "Mergulho rápido no preto" },
];

export const SOUNDS: { id: string; label: string }[] = [
  { id: "auto", label: "Automático (combina com o efeito)" },
  { id: "whoosh", label: "Whoosh" },
  { id: "whoosh-longo", label: "Whoosh longo" },
  { id: "swish", label: "Swish" },
  { id: "estalo", label: "Estalo" },
  { id: "impacto", label: "Impacto" },
  { id: "glitch", label: "Glitch" },
  { id: "obturador", label: "Obturador" },
  { id: "zip", label: "Zip" },
  { id: "none", label: "Sem som" },
];
const AUTO_SOUND: Record<string, string> = { flash: "whoosh", whip: "swish", zoom: "impacto", glitch: "glitch", fade: "whoosh-longo" };

const DEFAULT_TR: TransitionsCfg = { effect: "off", sound: "auto", volume: 35, at: { images: true, cameras: false, cuts: false }, marks: [] };

/** Inspector · Transições: efeito + som (vindos da edvid), onde entram sozinhas e marcações à mão no cursor. */
export function TransitionsPanel({ clip, busy, handlers }: { clip: Clip; busy: boolean; handlers: MediaHandlers }) {
  const cfg = clip.transitions ?? DEFAULT_TR;
  const lock = locked(clip, busy);
  const [vol, setVol] = useState(cfg.volume);
  const preview = () => {
    const snd = cfg.sound === "auto" ? AUTO_SOUND[cfg.effect === "off" ? "flash" : cfg.effect] : cfg.sound;
    if (!snd || snd === "none") return;
    const a = new Audio(`/sfx/transicoes/${snd}.mp3`);
    a.volume = Math.min(1, vol / 100 + 0.2);
    void a.play().catch(() => undefined);
  };
  const off = cfg.effect === "off";
  const pts = handlers.points();
  const skipped = cfg.skip?.length ?? 0;
  const autos = pts.filter((p) => p.kind !== "mark").length;
  return (
    <div className="space-y-2.5">
      <Segmented value={cfg.effect} options={EFFECTS} disabled={lock} onChange={(effect) => handlers.onTransitions({ effect })} />
      <p className="text-[12px] text-muted">{EFFECTS.find((e) => e.id === cfg.effect)?.title}</p>
      {!off && (
        <div className="space-y-1">
          {(
            [
              ["images", "Na entrada e saída das imagens"],
              ["cameras", "Nas trocas de câmera"],
              ["cuts", "Nas emendas (pausas e trechos tirados), espaçadas"],
            ] as const
          ).map(([k, label]) => (
            <label key={k} className="flex cursor-pointer items-center gap-2 text-[12px] text-fg">
              <input type="checkbox" className="accent-[#F5A524]" disabled={lock} checked={cfg.at[k]} onChange={(e) => handlers.onTransitions({ at: { [k]: e.target.checked } })} />
              {label}
            </label>
          ))}
        </div>
      )}
      <Row label="Som">
        <div className="flex items-center gap-1.5">
          <select
            value={cfg.sound}
            disabled={lock}
            onChange={(e) => handlers.onTransitions({ sound: e.target.value })}
            className="h-7 min-w-0 flex-1 rounded-[6px] border border-border bg-bg px-1 text-[12px] text-fg"
          >
            {SOUNDS.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
          <button onClick={preview} className="text-muted hover:text-fg" title="Ouvir" aria-label="Ouvir o som">
            <Volume2 className="size-4" />
          </button>
        </div>
      </Row>
      <Slider label="Volume" value={vol} min={0} max={100} step={5} fmt={(v) => `${v}%`} disabled={lock} onChange={setVol} onCommit={() => vol !== cfg.volume && handlers.onTransitions({ volume: vol })} />
      <div className="flex flex-wrap items-center gap-1.5 border-t border-border pt-2">
        <Button size="sm" disabled={lock} onClick={() => handlers.onMark(handlers.now())} title="Põe uma transição no ponto atual da prévia (tecla T)">
          Marcar no cursor
        </Button>
        <Button size="sm" variant="ghost" disabled={lock || !pts.length} onClick={() => handlers.onMark(handlers.now(), true)} title="Tira só a transição perto do cursor (até 0,4 s), marcada à mão ou automática; as outras ficam">
          Tirar a do cursor
        </Button>
        <span className="text-[12px] text-muted">
          {cfg.marks.length ? `${cfg.marks.length} marcada${cfg.marks.length > 1 ? "s" : ""} à mão` : "Nenhuma marcada à mão"}
          {!off && ` · ${autos} automática${autos === 1 ? "" : "s"}`}
        </span>
      </div>
      {skipped > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[12px] text-muted">
            {skipped} automática{skipped > 1 ? "s" : ""} tirada{skipped > 1 ? "s" : ""} à mão
          </span>
          <Button size="sm" variant="ghost" disabled={lock} onClick={() => handlers.onTransitions({ skip: [] })} title="Devolve todas as transições automáticas que você tirou neste corte">
            Restaurar automáticas
          </Button>
        </div>
      )}
    </div>
  );
}
