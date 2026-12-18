import { FramingBar } from "./components/FramingBar";
import { isOut } from "./lib";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeftRight, ArrowUpRight, ChevronLeft, ChevronRight, LockOpen } from "lucide-react";
import {
  api,
  mergePatch,
  mergeTextStyle,
  withTextStyle,
  type Batch,
  type Clip,
  type ClipStyle,
  type ClipWords,
  type PlayerProps,
  type TransitionPoint,
  type TextStyle,
  type TextStylePatch,
  type Wave,
} from "./api";
import { BatchList, StatusIcon, STATUS_META } from "./components/BatchList";
import { Inspector, type StyleHandlers, type VisualHandlers } from "./components/Inspector";
import { Player, type PlayerHandle, type PositionGuide } from "./components/Player";
import { CAPTION_DEFAULT_Y, captionHeightPct, hookHeightPct, type Positioning, type TextHandlers } from "./components/TextPanel";
import { Timeline, type Span } from "./components/Timeline";
import { HOOK_DEFAULTS, PHRASE_DEFAULTS } from "../../remotion/shortform/textStyle";
import { SettingsTransfer } from "./components/SettingsTransfer";
import { Transcript, type TranscriptAction } from "./components/Transcript";
import type { ZoomHandlers } from "./components/ZoomPanel";
import type { MediaHandlers } from "./components/MediaPanel";
import { Button } from "./components/ui/button";
import { Kbd } from "./components/ui/kbd";
import { cn } from "./lib";

const OPEN = new Set(["pendente", "editado", "ajuste_pedido"]);

export function App() {
  const [batch, setBatch] = useState<Batch | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(() => decodeURIComponent(location.hash.slice(1)) || null);
  const [props, setProps] = useState<PlayerProps | null>(null);
  const [words, setWords] = useState<ClipWords | null>(null);
  const [wave, setWave] = useState<Wave | null>(null);
  const [loadingClip, setLoadingClip] = useState(false);
  const [currentSec, setCurrentSec] = useState(0);
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const [coverView, setCoverView] = useState(false);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);
  const [noteOpen, setNoteOpen] = useState(false);
  const [transferOpen, setTransferOpen] = useState(false);
  // Muda depois de uma importação: recarrega props, palavras e tipografia do corte aberto.
  const [reloadKey, setReloadKey] = useState(0);
  const [note, setNote] = useState("");
  const player = useRef<PlayerHandle>(null);
  const getFrame = useCallback(() => player.current?.frame() ?? 0, []);
  const noteRef = useRef<HTMLTextAreaElement>(null);
  // Tipografia/posição: estado local para prévia instantânea; grava com debounce.
  const [ts, setTs] = useState<TextStyle>({});
  const [positioning, setPositioning] = useState<Positioning>(null);
  const [hover, setHover] = useState<Span | null>(null);
  const tsRef = useRef<TextStyle>({});
  const tsClip = useRef<string | null>(null);
  const pending = useRef<{ id: string; patch: TextStylePatch } | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const load = useCallback(async () => {
    try {
      const data = await api.batch();
      setBatch(data);
      return data;
    } catch (err) {
      setMessage({ text: `Falha ao carregar o lote: ${(err as Error).message}`, error: true });
      return null;
    }
  }, []);

  useEffect(() => {
    void load().then((data) => {
      if (!data) return;
      setSelectedId((cur) =>
        cur && data.clips.some((c) => c.id === cur) ? cur : (data.clips.find((c) => OPEN.has(c.status)) ?? data.clips[0])?.id ?? null,
      );
    });
  }, [load]);

  useEffect(() => {
    const onHash = () => {
      const id = decodeURIComponent(location.hash.slice(1));
      if (id) setSelectedId(id);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Props da composição, transcrição e waveform do corte selecionado.
  useEffect(() => {
    if (!selectedId) return;
    history.replaceState(null, "", `#${encodeURIComponent(selectedId)}`);
    setNoteOpen(false);
    setNote("");
    setCoverView(false);
    setProps(null);
    setWords(null);
    setWave(null);
    setLoadingClip(true);
    let alive = true;
    Promise.allSettled([api.props(selectedId), api.words(selectedId), api.wave(selectedId)]).then(([p, w, wv]) => {
      if (!alive) return;
      if (p.status === "fulfilled") setProps(p.value);
      if (w.status === "fulfilled") setWords(w.value);
      if (wv.status === "fulfilled") setWave(wv.value);
      if (p.status === "rejected" && !String((p.reason as Error).message).includes("dress"))
        setMessage({ text: (p.reason as Error).message, error: true });
      setLoadingClip(false);
    });
    return () => {
      alive = false;
    };
  }, [selectedId, reloadKey]);

  // Tempo atual do player, para destacar a palavra falada.
  useEffect(() => {
    const t = setInterval(() => setCurrentSec((player.current?.frame() ?? 0) / 30), 150);
    return () => clearInterval(t);
  }, []);

  const rendering = batch?.render?.running;
  useEffect(() => {
    if (!rendering) return;
    const t = setInterval(() => void load(), 5000);
    return () => clearInterval(t);
  }, [rendering, load]);

  const clips = batch?.clips ?? [];
  const index = clips.findIndex((c) => c.id === selectedId);
  const clip: Clip | undefined = clips[index];

  // Waveform da trilha sonora do corte (faixa embaixo da waveform do vídeo).
  const stFile = clip?.soundtrack?.enabled ? clip.soundtrack.file : null;
  const [stWave, setStWave] = useState<(Wave & { duration: number }) | null>(null);
  useEffect(() => {
    setStWave(null);
    if (!stFile) return;
    let alive = true;
    api
      .soundtrackWave(stFile)
      .then((w) => alive && setStWave(w))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [stFile]);

  const go = useCallback(
    (delta: number) => {
      if (!clips.length) return;
      setSelectedId(clips[(Math.max(index, 0) + delta + clips.length) % clips.length].id);
    },
    [clips, index],
  );

  const run = useCallback(
    async (fn: () => Promise<unknown>, done: string, after?: (data: Batch | null) => void) => {
      setBusy(true);
      setMessage(null);
      try {
        await fn();
        const data = await load();
        setMessage({ text: done });
        after?.(data);
      } catch (err) {
        setMessage({ text: (err as Error).message, error: true });
      } finally {
        setBusy(false);
      }
    },
    [load],
  );

  /** Ajuste de corte: o backend grava no plano e devolve as props novas, aplicadas ao vivo no player. */
  const edit = (action: string, body: Record<string, unknown>, done: string) => {
    if (!clip) return;
    const id = clip.id;
    const at = player.current?.frame() ?? 0;
    void run(async () => {
      const res = await api.edit(action, id, body);
      if (id === selectedId) {
        setProps(res.props);
        setWords(res.words);
        requestAnimationFrame(() => player.current?.seek(Math.min(at, res.props.durationInFrames - 1) / 30));
      }
    }, done);
  };

  const flushText = useCallback(async () => {
    window.clearTimeout(timer.current);
    const job = pending.current;
    pending.current = null;
    if (!job) return;
    try {
      await api.edit("textstyle", job.id, { textStyle: job.patch });
      await load();
    } catch (err) {
      setMessage({ text: (err as Error).message, error: true });
    }
  }, [load]);

  useEffect(() => {
    if (!clip || tsClip.current === clip.id) return;
    void flushText();
    tsClip.current = clip.id;
    tsRef.current = clip.text_style ?? {};
    setTs(tsRef.current);
    setPositioning(null);
    setPicking(false);
  }, [clip?.id, flushText, reloadKey]);

  const textHandlers: TextHandlers = {
    onText: (patch, commit = true) => {
      if (!clip) return;
      const next = mergeTextStyle(tsRef.current, patch);
      tsRef.current = next;
      setTs(next);
      setProps((p) => p && withTextStyle(p, next));
      pending.current = { id: clip.id, patch: mergePatch(pending.current?.patch ?? {}, patch) };
      if (commit) {
        window.clearTimeout(timer.current);
        timer.current = window.setTimeout(() => void flushText(), 350);
      }
    },
    onLabel: (label) => edit("hook", { label }, label ? "Pill atualizado." : "Pill removido."),
    onPositioning: (kind) => {
      setPositioning(kind);
      if (kind) {
        player.current?.pause();
        const hookStart = tsRef.current.hook?.startSec ?? 0;
        // Frase: para no meio da primeira frase marcada (onde ela aparece inteira).
        const ph = ((props?.editData as Record<string, any> | undefined)?.phrases ?? [])[0] as { start: number; end: number } | undefined;
        player.current?.seek(
          kind === "hook" ? hookStart + 1.2
          : kind === "phrase" && ph ? Math.min(ph.end, ph.start + 1.4)
          : Math.max(5, (tsRef.current.hook?.endSec ?? 4.2) + 0.6),
        );
      }
    },
  };

  /** Desfazer/refazer no servidor (.history/ do job); devolve o texto e as props do estado restaurado. */
  const step = useCallback(
    (redo: boolean) => {
      if (!clip) return;
      const id = clip.id;
      const at = player.current?.frame() ?? 0;
      void run(
        async () => {
          await flushText();
          const res = await api.edit(redo ? "redo" : "undo", id);
          if (id === selectedId) {
            setProps(res.props);
            setWords(res.words);
            requestAnimationFrame(() => player.current?.seek(Math.min(at, res.props.durationInFrames - 1) / 30));
          }
        },
        redo ? "Refeito." : "Desfeito.",
        (data) => {
          const c = data?.clips.find((x) => x.id === id);
          if (c) {
            tsRef.current = c.text_style ?? {};
            setTs(tsRef.current);
          }
        },
      );
    },
    [clip, run, flushText, selectedId],
  );

  const visualHandlers: VisualHandlers = {
    onUndo: () => step(false),
    onRedo: () => step(true),
    onApplyAll: () => {
      if (!clip) return;
      const id = clip.id;
      void run(async () => {
        await flushText();
        await api.edit("visual-all", id);
      }, "Visual aplicado aos outros cortes do lote.");
    },
    onSaveDefault: () => {
      if (!clip) return;
      const id = clip.id;
      void run(async () => {
        await flushText();
        await api.edit("visual-default", id);
      }, "Visual salvo como padrão do projeto (presets/ivp-culto.yaml).");
    },
    scope: async () => {
      if (!clip) return { change: [], approved: [] };
      await flushText();
      return api.visualScope(clip.id);
    },
  };

  const guide: PositionGuide | null = (() => {
    if (!positioning || !clip) return null;
    if (positioning === "hook") {
      const h = ts.hook ?? {};
      return {
        kind: "hook",
        y: h.y ?? HOOK_DEFAULTS.y,
        heightPct: hookHeightPct(Math.max(1, clip.hook_lines.length), h.scale ?? 1, h.labelShow !== false && Boolean(clip.hook_label)),
        widthPct: h.maxWidth ?? HOOK_DEFAULTS.maxWidth,
        align: h.align === "justify" ? "center" : h.align ?? "center",
        onY: (y, commit) => textHandlers.onText({ hook: { y } }, commit),
      };
    }
    const c = ts.captions ?? {};
    if (positioning === "phrase") {
      const p = ts.phrase ?? {};
      const sc = (p.scale ?? PHRASE_DEFAULTS.scale) * 61;
      return {
        kind: "phrase",
        y: p.y ?? c.y ?? CAPTION_DEFAULT_Y,
        heightPct: (2 * sc * 1.1 * 100) / 1920,
        widthPct: 86,
        align: p.align === "justify" || !p.align ? "center" : p.align,
        onY: (y, commit) => textHandlers.onText({ phrase: { y } }, commit),
      };
    }
    return {
      kind: "captions",
      y: c.y ?? CAPTION_DEFAULT_Y,
      heightPct: captionHeightPct(clip.style.captions, c.scale ?? 1),
      widthPct: c.maxWidth ?? 86,
      align: c.align ?? "center",
      onY: (y, commit) => textHandlers.onText({ captions: { y } }, commit),
    };
  })();

  const nextOpenAfter = (data: Batch | null, fromId: string) => {
    if (!data) return;
    const list = data.clips;
    const start = list.findIndex((c) => c.id === fromId);
    for (let k = 1; k <= list.length; k++) {
      const c = list[(start + k) % list.length];
      if (OPEN.has(c.status)) return setSelectedId(c.id);
    }
  };

  const approve = () => {
    if (!clip || busy || isOut(clip.status) || clip.status === "renderizado") return;
    const id = clip.id;
    if (clip.status === "aprovado") return nextOpenAfter(batch, id);
    void run(() => api.approve(id), `${clip.title}: aprovado.`, (data) => nextOpenAfter(data, id));
  };

  const discard = () => {
    if (!clip || busy || clip.status === "renderizado") return;
    const undo = isOut(clip.status);
    void run(() => api.discard(clip.id, undo), undo ? "Corte restaurado." : `${clip.title}: descartado.`);
  };

  const sendNote = () => {
    if (!clip || !note.trim()) return;
    const id = clip.id;
    void run(() => api.requestChange(id, note.trim()), "Pedido enviado. O clipforge next entrega a nota à IA.", (data) => {
      setNoteOpen(false);
      setNote("");
      nextOpenAfter(data, id);
    });
  };

  const renderApproved = () => void run(() => api.renderApproved(), "Render dos aprovados iniciado.");

  /** Destrava um corte renderizado: o render atual vai para entrega/versões anteriores e o corte volta a editar. */
  const reopen = () => {
    if (!clip || busy || clip.status !== "renderizado") return;
    edit("reopen", {}, `${clip.title}: reaberto para editar. A versão renderizada ficou em entrega › versões anteriores.`);
  };

  const imported = async (msg: string) => {
    setTransferOpen(false);
    tsClip.current = null;
    await load();
    setReloadKey((k) => k + 1);
    setMessage({ text: msg });
  };

  const openLegacy = async () => {
    if (clip) await api.selectClip(clip.id).catch(() => undefined);
    window.open("/legacy", "_blank");
  };

  const zoomHandlers: ZoomHandlers = {
    onZoom: (patch) =>
      edit(
        "zoom",
        { zoom: patch },
        patch.mode === "off" ? "Zoom desligado." : patch.mode === "cuts" ? "Zoom em todas as emendas." : patch.mode === "marked" ? "Zoom só nos trechos marcados." : "Zoom atualizado.",
      ),
    onPickPoint: (on) => {
      setPicking(on);
      if (on) player.current?.pause();
    },
  };

  const nowSec = () => (player.current?.frame() ?? 0) / 30;
  const transitionPoints = (): TransitionPoint[] => (Array.isArray(props?.transitions) ? (props.transitions as TransitionPoint[]) : []);
  const mediaHandlers: MediaHandlers = {
    now: nowSec,
    seek: (sec) => player.current?.seek(sec),
    onAddImage: (body) =>
      edit("image", body, body.layout === "full" ? "Imagem em tela cheia colocada." : `Tela dividida com imagem ${body.layout === "top" ? "em cima" : "embaixo"}.`),
    onImageEdit: (image, patch) => edit("image-edit", { image, ...patch }, patch.remove ? "Imagem retirada." : "Imagem atualizada."),
    onCredit: (on) =>
      clip && edit("style", { elements: { ...clip.style.elements, imageCredit: on } }, on ? "Crédito da imagem visível." : "Crédito da imagem escondido."),
    onTransitions: (patch) =>
      edit("transitions", { transitions: patch }, patch.effect === "off" ? "Transições automáticas desligadas." : patch.skip ? "Transições automáticas restauradas." : "Transições atualizadas."),
    onMark: (at, remove) => {
      const near = transitionPoints().some((p) => Math.abs(p.at - at) < 0.4);
      edit("transition-mark", { at, remove: Boolean(remove) }, remove || near ? "Transição do cursor retirada." : "Transição marcada no cursor.");
    },
    points: () => transitionPoints(),
    onSoundtrack: (patch) =>
      edit(
        "soundtrack",
        { soundtrack: patch },
        patch.track
          ? "Trilha colocada no corte."
          : patch.enabled === false
            ? "Trilha desligada."
            : patch.enabled
              ? "Trilha ligada."
              : patch.offset !== undefined
                ? "Trecho da trilha ajustado."
                : "Volume da trilha ajustado.",
      ),
  };

  const styleHandlers: StyleHandlers = {
    onStyle: (patch: Partial<ClipStyle>) => edit("style", patch, "Estilo aplicado."),
    onHook: (lines, accentLine) => edit("hook", { lines, accentLine }, "Hook atualizado."),
    onCover: () => edit("cover", { frame: player.current?.frame() ?? 0 }, "Capa definida neste frame."),
    coverView,
    onCoverView: (on) => {
      setCoverView(on);
      player.current?.pause();
      if (on && clip?.cover_frame != null) player.current?.seek(clip.cover_frame / 30);
    },
  };

  const onTranscript = (a: TranscriptAction) => {
    if (a.kind === "edges") edit("edges", { start: a.start, end: a.end }, a.start != null ? "Início ajustado." : "Fim ajustado.");
    else if (a.kind === "span") edit("span", a, a.remove ? "Trecho removido." : "Trecho restaurado.");
    else if (a.kind === "spans")
      edit("span", { spans: a.spans, remove: a.remove }, a.remove ? "Trecho removido." : "Trecho restaurado.");
    else if (a.kind === "emphasis")
      edit("emphasis", { words: a.words, on: a.on }, a.on ? `Ênfase em ${a.words.length} palavra${a.words.length > 1 ? "s" : ""}.` : "Ênfase retirada.");
    else if (a.kind === "zoomsegs")
      edit("zoomseg", { spans: a.spans, on: a.on }, a.on ? `Zoom de ênfase em ${a.spans.length} trecho${a.spans.length > 1 ? "s" : ""}.` : "Zoom de ênfase retirado.");
    else if (a.kind === "phrase")
      edit("phrase", { spans: a.spans, on: a.on }, a.on ? `Frase em destaque em ${a.spans.length} trecho${a.spans.length > 1 ? "s" : ""}.` : "Frase em destaque retirada.");
    else if (a.kind === "gap") edit("gap", a, "Pausa ajustada à mão.");
    else if (a.kind === "hide")
      edit("hide", { words: a.words, hidden: a.hidden }, a.hidden ? `${a.words.length} palavra${a.words.length > 1 ? "s ocultas" : " oculta"} na legenda.` : "Palavra de volta na legenda.");
    else if (a.kind === "word") edit("word", { seg: a.seg, wi: a.wi, text: a.text }, `Palavra corrigida: "${a.text}".`);
    else if (a.kind === "zoomseg") edit("zoomseg", a, "Ênfase do trecho atualizada.");
    else if (a.kind === "split")
      edit("split", { at: a.at, remove: Boolean(a.remove) }, a.remove ? "Blocos juntados de novo." : "Bloco dividido no cursor.");
    else if (a.kind === "joins")
      edit("joins", a, a.mode === "none" ? "Emendas secas." : `${a.mode === "j" ? "J-cut" : "L-cut"} de ${a.ms} ms nas emendas.`);
    else edit("silences", a, a.enabled ? `Silêncios acima de ${a.min_pause_ms} ms removidos.` : "Silêncios mantidos.");
  };

  useEffect(() => {
    if (noteOpen) noteRef.current?.focus();
  }, [noteOpen]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      const typing = target.closest("textarea, input:not([type=range]):not([type=checkbox])");
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "z" && !typing) {
        e.preventDefault();
        if (!busy) step(e.shiftKey);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "y" && !typing) {
        e.preventDefault();
        if (!busy) step(true);
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (typing) return;
      const map: Record<string, () => void> = {
        a: approve,
        n: () => clip && clip.status !== "descartado" && setNoteOpen(true),
        x: discard,
        j: () => player.current?.back(),
        k: () => player.current?.toggle(),
        " ": () => player.current?.toggle(),
        l: () => player.current?.forward(),
        t: () => clip && !busy && !isOut(clip.status) && clip.status !== "renderizado" && mediaHandlers.onMark(nowSec()),
        arrowleft: () => go(-1),
        arrowright: () => go(1),
      };
      const fn = map[e.key.toLowerCase()];
      if (fn) {
        e.preventDefault();
        fn();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!batch || !clip) {
    return (
      <div className="flex h-full items-center justify-center text-muted">
        {message?.error ? message.text : "Carregando o lote…"}
      </div>
    );
  }

  const finished = clip.status === "renderizado";
  const waiting = clips.filter((c) => c.status === "aprovado").length;

  return (
    <div className="grid h-full grid-cols-[clamp(190px,15vw,260px)_minmax(0,1fr)_clamp(320px,25vw,380px)] grid-rows-[40px_minmax(0,1fr)_auto]">
      <header className="col-span-3 flex items-center justify-between border-b border-border bg-surface px-4">
        <div className="flex items-center gap-3">
          <span className="font-semibold text-fg">ClipForge</span>
          <span className="text-muted">Revisão</span>
          <span className="text-muted tabular-nums">{batch.job}</span>
        </div>
        <div className="flex items-center gap-4">
          <button
            onClick={() => setTransferOpen(true)}
            title="Levar todos os ajustes para outro computador: copiar e colar um código"
            className="flex items-center gap-1.5 text-[12px] text-muted hover:text-fg"
          >
            <ArrowLeftRight className="size-3.5" />
            Exportar / importar ajustes
          </button>
          <button onClick={openLegacy} className="flex items-center gap-1 text-[12px] text-muted hover:text-fg">
            Editor antigo
            <ArrowUpRight className="size-3.5" />
          </button>
        </div>
      </header>

      <BatchList batch={batch} selectedId={clip.id} onSelect={(c) => setSelectedId(c.id)} onRender={renderApproved} onRefresh={() => void load()} busy={busy} />

      {/* Centro: player (vertical, cresce com a altura) e transcrição lado a lado, com rolagem própria; a linha do
          tempo fica na base, na largura toda. Em telas baixas nada some para fora da tela. */}
      <main className="grid min-h-0 min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)_auto] bg-bg">
        <div className="flex min-h-0 min-w-0" style={{ containerType: "size" }}>
        <div className="flex min-h-0 shrink-0 flex-col" style={{ width: "min(calc((100cqh - 116px) * 0.5625 + 32px), 58cqw)", minWidth: 300 }}>
        <div className="flex min-h-0 flex-1 justify-center">
        <Player
          ref={player}
          props={props}
          loading={loadingClip}
          fallbackUrl={clip.preview.url}
          guide={picking ? null : guide}
          cover={coverView}
          coverPan={
            coverView && clip.dressed && clip.status !== "renderizado"
              ? {
                  x: ts.cover?.imgX ?? 0,
                  y: ts.cover?.imgY ?? 0,
                  scale: ts.cover?.imgScale ?? 1,
                  onChange: (p, commit) => textHandlers.onText({ cover: p }, commit),
                }
              : null
          }
          pickPoint={
            picking
              ? {
                  x: clip.zoom?.x,
                  y: clip.zoom?.y,
                  onPick: (px, py) => {
                    setPicking(false);
                    edit("zoom", { zoom: { x: px, y: py, anchor: "free" } }, "Ponto do zoom definido.");
                  },
                }
              : null
          }
        />
        </div>
        {typeof props?.framingWarning === "string" && (
          <p role="alert" className="mx-2 mb-1 rounded-[6px] border border-adjust/50 bg-surface-2 px-2 py-1 text-center text-[12px] text-fg">
            {props.framingWarning}
          </p>
        )}
        <FramingBar
          disabled={busy || finished || isOut(clip.status) || !clip.dressed}
          onPick={(side, fromHere) =>
            edit(
              "framing",
              { side, at: fromHere ? (player.current?.frame() ?? 0) / 30 : null },
              side === "auto"
                ? "Enquadramento automático."
                : `Fixado em quem está à ${side === "left" ? "esquerda" : "direita"}${fromHere ? " daqui em diante" : " no corte todo"}.`,
            )
          }
        />
        </div>
        <div className="flex min-h-0 min-w-0 flex-1 flex-col border-l border-border bg-surface">
          <Transcript
            words={words}
            currentSec={currentSec}
            busy={busy || finished || isOut(clip.status)}
            onSeek={(t) => player.current?.seek(t)}
            onAction={onTranscript}
            hover={hover}
            onHover={setHover}
            zoomSegments={clip.zoom_segments ?? []}
          />
        </div>
        </div>
        {words ? (
          <Timeline
            words={words}
            wave={wave}
            busy={busy || finished || isOut(clip.status)}
            getFrame={getFrame}
            onSeek={(t) => player.current?.seek(t)}
            onAction={onTranscript}
            hover={hover}
            onHover={setHover}
            zoomSegments={clip.zoom_segments ?? []}
            joins={clip.joins ?? { mode: "j", ms: 350 }}
            soundtrack={
              clip.soundtrack?.enabled && clip.soundtrack.file
                ? {
                    name: clip.soundtrack.track ?? clip.soundtrack.file,
                    offset: clip.soundtrack.offset ?? 0,
                    duration: clip.soundtrack.duration || stWave?.duration || 0,
                    wave: stWave,
                  }
                : null
            }
            onSoundtrackOffset={(offset) => mediaHandlers.onSoundtrack({ offset })}
            onBoundary={(at, choice) =>
              edit(
                "transition-boundary",
                { at, choice },
                choice.effect === "auto"
                  ? "Emenda de volta à transição automática."
                  : choice.effect === "off"
                    ? "Sem transição nesta emenda."
                    : choice.sound !== undefined || choice.volume !== undefined
                      ? "Som da transição atualizado."
                      : "Transição escolhida para esta emenda.",
              )
            }
          />
        ) : (
          <div className="h-[98px] border-t border-border bg-surface" />
        )}
      </main>

      <Inspector
        clip={clip}
        busy={busy}
        handlers={styleHandlers}
        ts={ts}
        textHandlers={textHandlers}
        visualHandlers={visualHandlers}
        zoomHandlers={zoomHandlers}
        mediaHandlers={mediaHandlers}
        picking={picking}
      />

      <footer className="col-span-3 border-t border-border bg-surface">
        {noteOpen && (
          <div className="flex items-start gap-3 border-b border-border px-4 py-3">
            <textarea
              ref={noteRef}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setNoteOpen(false);
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) sendNote();
              }}
              rows={2}
              placeholder="O que a IA deve mudar? Ex.: o trecho precisa da pergunta anterior; a ideia central não fecha."
              className="min-h-[52px] flex-1 resize-none rounded-[6px] border border-border bg-bg px-3 py-2 text-fg placeholder:text-muted focus:border-adjust focus:outline-none"
            />
            <div className="flex flex-col gap-2">
              <Button variant="primary" disabled={!note.trim() || busy} onClick={sendNote}>
                Enviar <Kbd>Ctrl ↵</Kbd>
              </Button>
              <Button variant="ghost" onClick={() => setNoteOpen(false)}>
                Cancelar <Kbd>Esc</Kbd>
              </Button>
            </div>
          </div>
        )}
        <div className="flex h-14 items-center justify-between px-4">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex items-center">
              <Button variant="ghost" size="sm" className="w-7 px-0" aria-label="Corte anterior" onClick={() => go(-1)}>
                <ChevronLeft className="size-4" />
              </Button>
              <span className="w-14 text-center text-muted tabular-nums">
                {index + 1} de {clips.length}
              </span>
              <Button variant="ghost" size="sm" className="w-7 px-0" aria-label="Próximo corte" onClick={() => go(1)}>
                <ChevronRight className="size-4" />
              </Button>
            </div>
            <span className="flex items-center gap-1.5 whitespace-nowrap text-fg">
              <StatusIcon status={clip.status} />
              {STATUS_META[clip.status].label}
            </span>
            {message && (
              <span className={cn("min-w-0 truncate text-[12px]", message.error ? "text-discarded" : "text-muted")}>
                {message.text}
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button variant="danger" disabled={busy || finished} onClick={discard}>
              {isOut(clip.status) ? "Restaurar" : "Descartar"} <Kbd>X</Kbd>
            </Button>
            <Button disabled={busy || finished || isOut(clip.status)} onClick={() => setNoteOpen(true)}>
              Pedir ajuste à IA <Kbd>N</Kbd>
            </Button>
            {finished ? (
              <Button
                variant="primary"
                disabled={busy || Boolean(rendering)}
                onClick={reopen}
                title="Volta o corte para edição. O vídeo já renderizado fica guardado em entrega › versões anteriores."
              >
                <LockOpen className="size-4" /> Reabrir para editar
              </Button>
            ) : (
              <Button variant="primary" disabled={busy || isOut(clip.status)} onClick={approve}>
                {clip.status === "aprovado" ? "Aprovado · próximo" : "Aprovar e próximo"} <Kbd>A</Kbd>
              </Button>
            )}
            <div className="mx-1 h-6 w-px bg-border" />
            <Button disabled={!waiting || busy || Boolean(rendering)} onClick={renderApproved}>
              {rendering ? `Renderizando ${batch.render?.done ?? 0}/${batch.render?.total ?? 0}` : `Renderizar aprovados${waiting ? ` (${waiting})` : ""}`}
            </Button>
          </div>
        </div>
      </footer>
      <SettingsTransfer open={transferOpen} onClose={() => setTransferOpen(false)} onImported={(m) => void imported(m)} />
    </div>
  );
}
