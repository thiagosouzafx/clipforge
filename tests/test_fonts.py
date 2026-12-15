"""Fontes: Google Fonts em cache local, substituta da fonte comercial ausente e presets antigos (sem internet)."""

from __future__ import annotations

import json

import pytest

from clipforge import fonts


@pytest.fixture
def net(monkeypatch):
    """Google Fonts falso: CSS2 aponta para um arquivo; cada download fica registrado."""
    calls = []

    def fake_get(url):
        calls.append(url)
        if url.startswith(fonts.CSS_API):
            return b"@font-face { src: url(https://fonts.gstatic.com/s/x/v1/abc.ttf) format('truetype'); }"
        if url == fonts.CATALOG_URL:
            meta = {"familyMetadataList": [
                {"family": "Playfair Display", "category": "Serif", "fonts": {"400": {}, "700": {}, "400i": {}},
                 "popularity": 5},
                {"family": "Unbounded", "category": "Display", "fonts": {"600": {}, "900": {}}, "popularity": 50},
            ]}
            return (")]}'\n" + json.dumps(meta)).encode()
        return b"TTF-" + url.encode()

    monkeypatch.setattr(fonts, "_get", fake_get)
    return calls


def test_caminho_do_google_diz_qual_fonte_e():
    assert fonts.google_path("Playfair Display", 700, True) == "google/playfair-display/PlayfairDisplay-700Italic.ttf"
    assert fonts.parse_spec("Unbounded:900") == ("Unbounded", 900, False)
    assert fonts.parse_spec("Lora:400i") == ("Lora", 400, True)
    assert fonts.parse_spec("Inter") == ("Inter", 400, False)


def test_baixa_uma_vez_para_o_cache(tmp_path, net):
    rel = fonts.download("Unbounded", 900, root=tmp_path)
    assert rel == "google/unbounded/Unbounded-900.ttf" and (tmp_path / rel).read_bytes().startswith(b"TTF-")
    assert "family=Unbounded:wght@900" in net[0]
    n = len(net)
    assert fonts.download("Unbounded", 900, root=tmp_path) == rel and len(net) == n  # offline depois do 1º


def test_outro_pc_baixa_pelo_caminho(tmp_path, net):
    fonts.catalog(root=tmp_path)  # catálogo em cache recupera o espaço do nome da família
    rel = "google/playfair-display/PlayfairDisplay-700Italic.ttf"
    assert fonts.ensure(rel, root=tmp_path) and (tmp_path / rel).is_file()
    assert "family=Playfair%20Display:ital,wght@1,700" in net[-2]


def test_fonte_local_presente_nao_baixa_nada(tmp_path, net):
    (tmp_path / "minha").mkdir()
    (tmp_path / "minha" / "Marca.ttf").write_bytes(b"x")
    assert fonts.ensure("minha/Marca.ttf", root=tmp_path) and not net
    assert not fonts.ensure("minha/Outra.ttf", root=tmp_path)  # local ausente sem substituta


def test_comercial_ausente_ganha_substituta_e_presente_fica(tmp_path, net):
    missing = fonts.prepare({"Widescreen-Ex-SemiBold.ttf", "ivpcast/Widescreen-Ex-Black.ttf"}, root=tmp_path)
    assert missing == []
    sub = tmp_path / "substituta"
    assert (sub / "Widescreen-Ex-SemiBold.ttf").read_bytes() == (tmp_path / "google/unbounded/Unbounded-600.ttf").read_bytes()
    assert (sub / "ivpcast" / "Widescreen-Ex-Black.ttf").is_file()
    # Com a original copiada à mão, ela manda (a substituta não é usada nem refeita).
    (tmp_path / "Widescreen-Ex-SemiBold.ttf").write_bytes(b"orig")
    assert fonts.ensure_substitute("Widescreen-Ex-SemiBold.ttf", root=tmp_path) == "Widescreen-Ex-SemiBold.ttf"
    assert "Widescreen-Ex-SemiBold.ttf" not in fonts.local_missing(tmp_path)


def test_preset_troca_a_substituta(tmp_path, net):
    preset = {"fontes": {"substitutas": {"marca/Logo.ttf": "Archivo Black:400"}}}
    assert fonts.ensure_substitute("marca/Logo.ttf", root=tmp_path, preset=preset) == "substituta/marca/Logo.ttf"
    assert any("family=Archivo%20Black:wght@400" in u for u in net)


def test_preset_antigo_com_caminhos_continua_valendo():
    preset = {"text": {"hook": {"font": "ivpcast/Widescreen-Ex-Black.ttf", "y": 40}},
              "panel": {"text": {"captions": {"font": "poppins/Poppins-Black.ttf", "emphFont": "google/inter/Inter-700.ttf",
                                              "labelFont": "nao-e-fonte", "color": "#fff"}}}}
    assert fonts.look_fonts(preset) == {"ivpcast/Widescreen-Ex-Black.ttf", "poppins/Poppins-Black.ttf",
                                        "google/inter/Inter-700.ttf"}


def test_sem_internet_nao_derruba(tmp_path, monkeypatch):
    def offline(url):
        raise OSError("sem rede")

    monkeypatch.setattr(fonts, "_get", offline)
    assert fonts.prepare({"google/inter/Inter-700.ttf"}, root=tmp_path) == ["google/inter/Inter-700.ttf"]
    assert fonts.catalog(root=tmp_path) == []


def test_busca_no_catalogo(tmp_path, net):
    assert [f["family"] for f in fonts.search("unb", root=tmp_path)] == ["Unbounded"]
    assert fonts.search("", root=tmp_path)[0]["family"] == "Playfair Display"  # mais populares primeiro
    assert fonts.search("play", root=tmp_path)[0]["weights"] == [400, 700]
