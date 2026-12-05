"""Suíte de testes automatizados da Barreira de Qualidade de Tracking do ClipForge.

Cobre integralmente os requisitos de enquadramento e rastreamento cinematográfico:
1. Crop vertical 9:16 rigorosamente restrito aos limites físicos da imagem (303.75 <= x <= 1616.25).
2. Coordenadas válidas (sem NaN, Inf, None ou valores negativos).
3. Continuidade de movimento sem saltos bruscos descontrolados (velocidade <= 250 px/s).
4. Detecção de perda prolongada de sujeito (rejeita gaps > 2.5s e taxa < 85%).
5. Sujeito mantido dentro da janela 9:16 em 100% das detecções válidas.
6. Bloqueio automático (fail-closed) de cortes com enquadramento comprometido.
"""

from __future__ import annotations

from pathlib import Path
import unittest
from clipforge.tracking import (
    MIN_CAMERA_X,
    MAX_CAMERA_X,
    DEFAULT_CENTER_X,
    VISIBLE_CROP_WIDTH,
    HALF_CROP_WIDTH,
    validate_tracking_trajectory,
    nms_boxes,
)
import numpy as np


class TestTrackingQualityBarrier(unittest.TestCase):
    """Testes unitários da Barreira de Qualidade de Tracking e Auto-Reframe."""

    def test_crop_physical_limits(self):
        """O crop 9:16 deve respeitar os limites físicos exatos para evitar barras pretas em 1920x1080."""
        self.assertAlmostEqual(VISIBLE_CROP_WIDTH, 607.5, places=2)
        self.assertAlmostEqual(HALF_CROP_WIDTH, 303.75, places=2)
        self.assertAlmostEqual(MIN_CAMERA_X, 303.75, places=2)
        self.assertAlmostEqual(MAX_CAMERA_X, 1616.25, places=2)

    def test_valid_trajectory_passes(self):
        """Uma trajetória suave, centralizada e com detecção completa deve passar sem ressalvas."""
        samples = []
        for i in range(20):
            t = i * 0.5
            # Movimento suave de 950 para 970
            cam_x = 950.0 + i * 1.0
            box = [cam_x - 50.0, 450.0, cam_x + 50.0, 1000.0]
            samples.append({
                "t": t,
                "x": cam_x,
                "preacher_x": cam_x,
                "detected": True,
                "box": box,
            })

        res = validate_tracking_trajectory(samples, clip_duration=10.0)
        self.assertTrue(res["is_valid"])
        self.assertEqual(len(res["issues"]), 0)
        self.assertGreaterEqual(res["detection_rate"], 0.85)
        self.assertLessEqual(res["max_loss_gap_seconds"], 2.5)
        self.assertGreaterEqual(res["subject_contained_rate"], 0.98)

    def test_crop_out_of_bounds_blocked(self):
        """Coordenada fora dos limites físicos (ex: x < 303.75 ou x > 1616.25) deve bloquear o corte."""
        samples = [
            {"t": 0.0, "x": 300.0, "detected": True, "box": [250, 400, 350, 900]},  # Abaixo de MIN_CAMERA_X
            {"t": 0.5, "x": 400.0, "detected": True, "box": [350, 400, 450, 900]},
        ]
        res = validate_tracking_trajectory(samples, clip_duration=1.0)
        self.assertFalse(res["is_valid"])
        self.assertTrue(any("fora dos limites físicos" in issue for issue in res["issues"]))

    def test_nan_or_invalid_coordinate_blocked(self):
        """Coordenada NaN ou infinita deve ser imediatamente rejeitada."""
        samples = [
            {"t": 0.0, "x": float("nan"), "detected": True, "box": [900, 400, 1000, 900]},
            {"t": 0.5, "x": 960.0, "detected": True, "box": [900, 400, 1000, 900]},
        ]
        res = validate_tracking_trajectory(samples, clip_duration=1.0)
        self.assertFalse(res["is_valid"])
        self.assertTrue(any("inválida" in issue for issue in res["issues"]))

    def test_abrupt_jump_blocked(self):
        """Saltos bruscos da câmera (> 250 px/s) desestabilizam o vídeo e devem bloquear o corte."""
        samples = [
            {"t": 0.0, "x": 900.0, "detected": True, "box": [850, 400, 950, 900]},
            {"t": 0.5, "x": 1200.0, "detected": True, "box": [1150, 400, 1250, 900]},  # 300 px em 0.5s = 600 px/s!
        ]
        res = validate_tracking_trajectory(samples, clip_duration=1.0)
        self.assertFalse(res["is_valid"])
        self.assertTrue(any("Salto brusco excessivo" in issue for issue in res["issues"]))

    def test_prolonged_detection_loss_blocked(self):
        """Perda de detecção do pregador por mais de 2.5 segundos consecutivos deve bloquear o corte."""
        samples = []
        for i in range(12):
            t = i * 0.5
            detected = i < 2 or i > 8  # Lacuna de t=1.0s até t=4.0s (3.0s sem detecção)
            samples.append({
                "t": t,
                "x": 960.0,
                "detected": detected,
                "box": [910, 400, 1010, 900] if detected else None,
            })
        res = validate_tracking_trajectory(samples, clip_duration=6.0)
        self.assertFalse(res["is_valid"])
        self.assertTrue(any("Perda prolongada de detecção" in issue for issue in res["issues"]))

    def test_subject_outside_crop_window_blocked(self):
        """Se o pregador estiver fora da janela 9:16 calculada, o corte deve ser rejeitado."""
        samples = []
        for i in range(10):
            t = i * 0.5
            cam_x = 960.0
            # Pregador caminhou para x=500, enquanto a câmera ficou travada em 960!
            # Janela visível da câmera é [960 - 303.75, 960 + 303.75] = [656.25, 1263.75]
            # Como x=500 está muito abaixo de 656.25, ele está fora do enquadramento!
            box = [450.0, 400.0, 550.0, 950.0]
            samples.append({
                "t": t,
                "x": cam_x,
                "preacher_x": 500.0,
                "detected": True,
                "box": box,
            })
        res = validate_tracking_trajectory(samples, clip_duration=5.0)
        self.assertFalse(res["is_valid"])
        self.assertTrue(any("fora do enquadramento vertical" in issue for issue in res["issues"]))

    def test_nms_float32_stability(self):
        """NMS não deve sofrer com overflow em float16 em caixas de alta resolução."""
        boxes = np.array([
            [100.0, 200.0, 500.0, 1000.0],
            [110.0, 210.0, 510.0, 1010.0],
            [1200.0, 300.0, 1500.0, 900.0],
        ], dtype=np.float32)
        scores = np.array([0.9, 0.85, 0.75], dtype=np.float32)
        keep = nms_boxes(boxes, scores, iou_threshold=0.5)
        self.assertEqual(len(keep), 2)  # Primeira e terceira caixas mantidas
        self.assertEqual(keep[0], 0)
        self.assertEqual(keep[1], 2)

    def test_compute_box_iou(self):
        """IoU entre duas caixas com interseção e sem interseção."""
        from clipforge.tracking import compute_box_iou
        b1 = [100.0, 100.0, 300.0, 300.0]
        b2 = [200.0, 100.0, 400.0, 300.0]
        iou = compute_box_iou(b1, b2)
        # Interseção: [200..300, 100..300] = 100 * 200 = 20000
        # União: 40000 + 40000 - 20000 = 60000 -> 1/3
        self.assertAlmostEqual(iou, 1.0 / 3.0, places=3)

        # Sem sobreposição
        b3 = [500.0, 500.0, 600.0, 600.0]
        self.assertEqual(compute_box_iou(b1, b3), 0.0)

    def test_regression_clip17_seated_musician_swap_fails(self):
        """Regressão Crítica do clip-17: Seguir o músico sentado no teclado deve FALHAR.

        Mesmo que o bounding box do músico esteja 100% contido no crop (o que enganou o
        validador antigo com falso 100%), a barreira independente deve rejeitar por:
        1. Violação de zona proibida de intruso sentado no teclado (x <= 520, y1 >= 490).
        2. Perda do pregador real nas âncoras independentes (t=32.5s em x=1159.5 e t=37.0s em x=636.4).
        """
        from clipforge.tracking import validate_tracking_independent

        # Simula a trajetória com erro (v2): câmera presa em x ≈ 440 seguindo o músico
        flawed_samples = []
        for i in range(121):
            t = round(i * 0.5, 2)
            if t < 30.5:
                cam_x = 750.0
                box = [700.0, 380.0, 800.0, 960.0]
            else:
                # Travou no músico em x ≈ 433
                cam_x = 443.0
                box = [383.0, 505.0, 483.0, 850.0]  # Músico sentado de cabeça baixa
            flawed_samples.append({
                "t": t,
                "x": cam_x,
                "preacher_x": box[0] + 50.0,
                "detected": True,
                "box": box,
            })

        # Âncoras do pregador real no master original
        ground_truth_c17 = [
            {"t": 2.0, "x": 746.3, "label": "Púlpito Central"},
            {"t": 27.0, "x": 554.6, "label": "Extremo Esquerdo"},
            {"t": 32.5, "x": 1159.5, "label": "Extrema Direita"},
            {"t": 37.0, "x": 636.4, "label": "Retorno Centro-Esquerda"},
            {"t": 50.0, "x": 840.0, "label": "Púlpito Central"},
        ]

        res = validate_tracking_independent(
            flawed_samples,
            clip_duration=60.0,
            ground_truth_anchors=ground_truth_c17,
        )

        self.assertFalse(res["is_valid"], "Trajetória que segue o músico não pode passar!")
        self.assertEqual(res["status"], "blocked")
        # Deve acusar troca de identidade para músico sentado
        self.assertTrue(
            any("músico sentado" in issue or "Troca de identidade" in issue for issue in res["issues"]),
            f"Deveria detectar intruso/músico sentado. Issues: {res['issues']}",
        )
        # Deve acusar perda do pregador real na âncora de t=32.5s (extrema direita)
        self.assertTrue(
            any("t=32.5" in issue for issue in res["issues"]),
            f"Deveria falhar na âncora t=32.5s. Issues: {res['issues']}",
        )

    def test_regression_clip17_corrected_v3_passes(self):
        """A trajetória corrigida do clip-17 (v3) deve passar com 100% nas âncoras independentes."""
        from clipforge.tracking import validate_tracking_independent

        ground_truth_c17 = [
            {"t": 2.0, "x": 746.3, "label": "Púlpito Central"},
            {"t": 27.0, "x": 554.6, "label": "Extremo Esquerdo"},
            {"t": 32.5, "x": 1159.5, "label": "Extrema Direita"},
            {"t": 37.0, "x": 636.4, "label": "Retorno Centro-Esquerda"},
            {"t": 50.0, "x": 840.0, "label": "Púlpito Central"},
        ]

        # Trajetória v3 corrigida
        corrected_samples = []
        for i in range(121):
            t = round(i * 0.5, 2)
            if t <= 20.0:
                cx = 746.0
            elif t <= 27.0:
                cx = 663.0  # Pregador em 554.6 contido no crop [359..966]
            elif t <= 34.0:
                cx = 1040.0  # Pregador em 1159.5 contido no crop [736..1343]
            elif t <= 45.0:
                cx = 726.0  # Pregador em 636.4 contido no crop [422..1029]
            else:
                cx = 850.0  # Pregador no púlpito central [546..1153]

            box = [cx - 60.0, 380.0, cx + 60.0, 960.0]  # Corpo em pé
            corrected_samples.append({
                "t": t,
                "x": cx,
                "preacher_x": cx,
                "detected": True,
                "box": box,
            })

        res = validate_tracking_independent(
            corrected_samples,
            clip_duration=60.0,
            ground_truth_anchors=ground_truth_c17,
        )

        self.assertTrue(res["is_valid"], f"Trajetória v3 válida deve passar. Issues: {res.get('issues')}")
        self.assertEqual(res["status"], "passed")
        self.assertEqual(res["anchor_accuracy_rate"], 1.0)
        self.assertEqual(len(res["issues"]), 0)

    def test_clip01_wide_movement_tracking(self):
        """Cenário clip-01: Deslocamento amplo pelo palco (617 px de pan) sem atrasos ou saltos."""
        from clipforge.tracking import validate_tracking_independent

        ground_truth_c01 = [
            {"t": 5.0, "x": 960.0, "label": "Centro"},
            {"t": 43.5, "x": 743.8, "label": "Extremo Esquerdo"},
            {"t": 90.5, "x": 1361.0, "label": "Extremo Direito"},
            {"t": 110.5, "x": 807.0, "label": "Passada Rápida"},
        ]

        # Amostras cobrindo 121s com pan suave e amortecido até os extremos
        samples = []
        for i in range(242):
            t = round(i * 0.5, 2)
            if t <= 25.0:
                p_x = 960.0
                cam_x = 960.0
            elif t <= 50.0:
                # Pregador caminha para a esquerda de 960.0 até 743.8
                alpha = (t - 25.0) / 25.0
                p_x = 960.0 + alpha * (743.8 - 960.0)
                cam_x = p_x + 10.0  # Câmera acompanha o pregador
            elif t <= 90.5:
                # Pregador caminha para o extremo direito de 743.8 até 1361.0
                alpha = (t - 50.0) / 40.5
                p_x = 743.8 + alpha * (1361.0 - 743.8)
                cam_x = p_x - 15.0  # Câmera acompanha
            else:
                # Retorno do extremo direito para 807.0
                alpha = min(1.0, (t - 90.5) / 20.0)
                p_x = 1361.0 + alpha * (807.0 - 1361.0)
                cam_x = p_x + 5.0

            box = [p_x - 50.0, 380.0, p_x + 50.0, 950.0]
            samples.append({
                "t": t,
                "x": round(float(cam_x), 2),
                "preacher_x": p_x,
                "detected": True,
                "box": box,
            })

        res = validate_tracking_independent(
            samples,
            clip_duration=121.0,
            ground_truth_anchors=ground_truth_c01,
        )
        self.assertTrue(res["is_valid"], f"clip-01 deve passar. Issues: {res.get('issues')}")
        self.assertEqual(res["status"], "passed")
        self.assertEqual(res["anchor_accuracy_rate"], 1.0)

    def test_ambiguity_results_in_needs_review(self):
        """Incerteza espacial ou lacuna moderada de detecção deve resultar em needs_review (fail-closed)."""
        from clipforge.tracking import validate_tracking_independent

        samples = []
        # 30 amostras com 4 amostras sem detecção: 26/30 = 86.7% (> 85%), lacuna = 2.0s (> 1.8s e <= 2.5s)
        for i in range(30):
            t = i * 0.5
            detected = not (10 <= i <= 13)  # Lacuna de 2.0s
            samples.append({
                "t": t,
                "x": 960.0,
                "preacher_x": 960.0 if detected else None,
                "detected": detected,
                "box": [910.0, 400.0, 1010.0, 950.0] if detected else None,
            })

        res = validate_tracking_independent(samples, clip_duration=15.0)
        self.assertFalse(res["is_valid"], "Incerteza não deve ser auto-aprovada!")
        self.assertEqual(res["status"], "needs_review")
        self.assertTrue(len(res["warnings"]) > 0)

    def test_remotion_keyframe_correspondence(self):
        """Divergência entre trajetória exportada e keyframes do Remotion deve falhar a barreira."""
        from clipforge.tracking import validate_tracking_independent

        samples = [
            {"t": 0.0, "x": 960.0, "detected": True, "box": [900, 400, 1020, 950]},
            {"t": 0.5, "x": 965.0, "detected": True, "box": [905, 400, 1025, 950]},
        ]
        # Remotion consome x=980.0 (desvio de 15 px!)
        divergent_remotion = [
            {"t": 0.0, "x": 960.0},
            {"t": 0.5, "x": 980.0},
        ]

        res = validate_tracking_independent(
            samples, clip_duration=1.0, remotion_keyframes=divergent_remotion
        )
        self.assertFalse(res["is_valid"])
        self.assertTrue(any("Divergência entre trajetória exportada e Remotion" in issue for issue in res["issues"]))


class TestTrackingProfilesAndPortability(unittest.TestCase):
    """Testes dos perfis desacoplados de tracking e portabilidade para novos formatos de vídeo."""

    def test_builtin_profiles_resolution(self):
        """Todos os 5 perfis embutidos devem ser resolvidos corretamente por nome e por enum."""
        from clipforge.tracking import (
            BUILTIN_PROFILES,
            TrackingMode,
            get_tracking_profile,
        )

        for name, expected_prof in BUILTIN_PROFILES.items():
            prof = get_tracking_profile(name)
            self.assertEqual(prof.name, expected_prof.name)
            self.assertEqual(prof.mode, expected_prof.mode)

        # Resolução por enum string
        self.assertEqual(get_tracking_profile("single_presenter").mode, TrackingMode.SINGLE_PRESENTER)
        self.assertEqual(get_tracking_profile("multi_speaker").mode, TrackingMode.MULTI_SPEAKER)
        self.assertEqual(get_tracking_profile("multicamera").mode, TrackingMode.MULTICAMERA)
        self.assertEqual(get_tracking_profile("wide_context").mode, TrackingMode.WIDE_CONTEXT)

        # Perfil customizado via dicionário
        custom = get_tracking_profile({
            "name": "custom_interview",
            "mode": "multi_speaker",
            "deadzone_px": 40.0,
            "max_pan_speed_px_sec": 300.0,
        })
        self.assertEqual(custom.name, "custom_interview")
        self.assertEqual(custom.mode, TrackingMode.MULTI_SPEAKER)
        self.assertEqual(custom.deadzone_px, 40.0)

    def test_generic_profile_allows_left_side_presenter(self):
        """No perfil generic_single_presenter, um participante no flanco esquerdo (x=420) NÃO deve ser barrado como intruso."""
        from clipforge.tracking import validate_tracking_independent

        samples = []
        for i in range(10):
            t = i * 0.5
            # Apresentador em pé ou sentado à mesa em x=420
            samples.append({
                "t": t,
                "x": 420.0,
                "preacher_x": 420.0,
                "detected": True,
                "box": [370.0, 500.0, 470.0, 850.0],
            })

        # Com perfil genérico, a ausência de zona proibida deve permitir a aprovação
        res_generic = validate_tracking_independent(
            samples,
            clip_duration=5.0,
            profile="generic_single_presenter",
        )
        self.assertTrue(
            res_generic["is_valid"],
            f"Perfil genérico deve permitir participante em x=420. Issues: {res_generic.get('issues')}"
        )
        self.assertEqual(res_generic["status"], "passed")

        # Já com perfil do culto (com regra específica de palco), o mesmo sujeito deve ser barrado
        res_culto = validate_tracking_independent(
            samples,
            clip_duration=5.0,
            profile="culto_palco_central",
        )
        self.assertFalse(res_culto["is_valid"])
        self.assertTrue(any("intruso" in issue or "zona proibida" in issue for issue in res_culto["issues"]))

    def test_multicamera_mode_permits_camera_cut_speed(self):
        """Em modo multicamera, saltos de câmera correspondentes a cortes de ângulo devem ser tolerados."""
        from clipforge.tracking import validate_tracking_independent

        samples = [
            {"t": 0.0, "x": 960.0, "preacher_x": 960.0, "detected": True, "box": [900, 300, 1020, 900]},
            # Corte de câmera na transmissão: salto de 960 para 1350 (diff=390 px) em 0.5s -> 780 px/s
            {"t": 0.5, "x": 1350.0, "preacher_x": 1350.0, "detected": True, "box": [1290, 300, 1410, 900]},
            {"t": 1.0, "x": 1350.0, "preacher_x": 1350.0, "detected": True, "box": [1290, 300, 1410, 900]},
        ]

        res = validate_tracking_independent(
            samples,
            clip_duration=1.0,
            profile="multicamera",
        )
        self.assertTrue(
            res["is_valid"],
            f"Modo multicâmera deve tolerar corte de ângulo de transmissão. Issues: {res.get('issues')}"
        )

    def test_wide_context_mode_properties(self):
        """Perfil wide_context deve possuir deadzone ampla e velocidade máxima moderada."""
        from clipforge.tracking import BUILTIN_PROFILES, TrackingMode

        wide_prof = BUILTIN_PROFILES["wide_context"]
        self.assertEqual(wide_prof.mode, TrackingMode.WIDE_CONTEXT)
        self.assertGreaterEqual(wide_prof.deadzone_px, 100.0)
        self.assertLessEqual(wide_prof.max_pan_speed_px_sec, 160.0)
        self.assertEqual(wide_prof.wide_context_anchor_x, 960.0)


C17_MASTER_PATH = Path("public/masters/clip-exp-17-testemunho-banheiro-coracao-medo-master.mp4")


class TestClip17RealFramesIntegration(unittest.TestCase):
    """Teste de integração ancorado em frames reais do master do clip-17.

    Diferente de testes puramente sintéticos, este teste valida o pipeline contra
    frames de vídeo reais (1920x1080) decodificados diretamente do master do clip-17.
    Comprova que no intervalo crítico (t=31.0s..37.0s):
    1. A inferência YOLOv5n real detecta simultaneamente o pregador e o músico no palco.
    2. A zona proibida do perfil de palco (culto_palco_central) classifica o músico real como intruso.
    3. Uma trajetória que trave nas coordenadas do músico real é categoricamente rejeitada pela
       barreira independente (detectando intruso e violação da âncora do pregador em t=32.5s).
    4. A trajetória real alinhada ao pregador mantém o orador contido e passa na barreira.
    """

    @unittest.skipUnless(C17_MASTER_PATH.exists(), "Master do clip-17 não encontrado")
    def test_real_frames_musician_detection_and_rejection(self):
        import av
        from clipforge.tracking import (
            detect_persons_in_frame,
            get_tracking_profile,
            is_in_forbidden_zone,
            validate_tracking_independent,
        )

        culto_prof = get_tracking_profile("culto_palco_central")

        container = av.open(str(C17_MASTER_PATH))
        stream = container.streams.video[0]
        tb = float(stream.time_base)

        target_timestamps = [31.0, 32.5, 37.0]
        frames_by_t = {}
        cur_idx = 0

        # Otimização: seek rápido para perto de 29s evitando decodificar frames iniciais
        container.seek(int(29.0 / stream.time_base), stream=stream)

        for frame in container.decode(stream):
            if frame.pts is None:
                continue
            t = float(frame.pts * tb)
            if cur_idx >= len(target_timestamps):
                break
            if t >= target_timestamps[cur_idx]:
                frames_by_t[target_timestamps[cur_idx]] = frame.to_ndarray(format="rgb24")
                cur_idx += 1
        container.close()

        self.assertEqual(len(frames_by_t), 3, "Deve ter capturado os 3 frames críticos reais")

        # 1. Frame t=31.0s: o pregador correu para o centro-direita e o músico está sentado no teclado
        people_31 = detect_persons_in_frame(frames_by_t[31.0], conf_threshold=0.30)
        musician_31 = next(
            (p for p in people_31 if 400.0 <= p["center_x"] <= 460.0 and p["box"][1] >= 480.0),
            None,
        )
        preacher_31 = next(
            (p for p in people_31 if 900.0 <= p["center_x"] <= 1050.0 and p["height"] >= 500.0),
            None,
        )

        self.assertIsNotNone(musician_31, "Músico real no teclado deve ser detectado em t=31.0s")
        self.assertIsNotNone(preacher_31, "Pregador real em pé deve ser detectado em t=31.0s")
        self.assertTrue(
            is_in_forbidden_zone(musician_31, culto_prof.forbidden_zones),
            f"Músico real ({musician_31['center_x']:.1f}) deve cair na zona proibida",
        )
        self.assertFalse(
            is_in_forbidden_zone(preacher_31, culto_prof.forbidden_zones),
            f"Pregador real ({preacher_31['center_x']:.1f}) NÃO deve cair na zona proibida",
        )

        # 2. Frame t=32.5s: pregador no ponto de extrema direita (x ≈ 1159.5)
        people_32 = detect_persons_in_frame(frames_by_t[32.5], conf_threshold=0.30)
        musician_32 = next(
            (p for p in people_32 if 400.0 <= p["center_x"] <= 460.0 and p["box"][1] >= 480.0),
            None,
        )
        preacher_32 = next(
            (p for p in people_32 if 1100.0 <= p["center_x"] <= 1220.0 and p["height"] >= 500.0),
            None,
        )

        self.assertIsNotNone(musician_32, "Músico real deve ser detectado em t=32.5s")
        self.assertIsNotNone(preacher_32, "Pregador real na extrema direita deve ser detectado em t=32.5s")
        self.assertTrue(is_in_forbidden_zone(musician_32, culto_prof.forbidden_zones))

        # 3. Comprovação da falha: uma trajetória que trave no músico real DEVE ser bloqueada
        flawed_samples = [
            {"t": 30.5, "x": 440.0, "preacher_x": musician_31["center_x"], "detected": True, "box": musician_31["box"]},
            {"t": 31.0, "x": 435.0, "preacher_x": musician_31["center_x"], "detected": True, "box": musician_31["box"]},
            {"t": 31.5, "x": 435.0, "preacher_x": musician_31["center_x"], "detected": True, "box": musician_31["box"]},
            {"t": 32.5, "x": 435.0, "preacher_x": musician_32["center_x"], "detected": True, "box": musician_32["box"]},
        ]
        ground_truth = [{"t": 32.5, "x": preacher_32["center_x"], "label": "Pregador Real Extrema Direita"}]

        res_flawed = validate_tracking_independent(
            flawed_samples,
            clip_duration=3.0,
            ground_truth_anchors=ground_truth,
            profile="culto_palco_central",
        )
        self.assertFalse(res_flawed["is_valid"], "Trajetória travada no músico real não pode passar!")
        self.assertEqual(res_flawed["status"], "blocked")
        self.assertTrue(
            any("Troca de identidade" in issue or "Falha de contenção" in issue for issue in res_flawed["issues"]),
            f"Esperava falha por intruso ou contenção do pregador real. Issues: {res_flawed['issues']}",
        )

        # 4. Comprovação da correção: trajetória seguindo o pregador real passa com 100%
        correct_samples = [
            {"t": 30.5, "x": 850.0, "preacher_x": 850.0, "detected": True, "box": [800, 450, 900, 1050]},
            {"t": 31.0, "x": 920.0, "preacher_x": preacher_31["center_x"], "detected": True, "box": preacher_31["box"]},
            {"t": 31.5, "x": 980.0, "preacher_x": 1050.0, "detected": True, "box": [1000, 450, 1100, 1050]},
            {"t": 32.5, "x": 1040.0, "preacher_x": preacher_32["center_x"], "detected": True, "box": preacher_32["box"]},
        ]
        res_correct = validate_tracking_independent(
            correct_samples,
            clip_duration=3.0,
            ground_truth_anchors=ground_truth,
            profile="culto_palco_central",
        )
        self.assertTrue(res_correct["is_valid"], f"Trajetória no pregador real deve passar. Issues: {res_correct['issues']}")
        self.assertEqual(res_correct["status"], "passed")
        self.assertEqual(res_correct["anchor_accuracy_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
