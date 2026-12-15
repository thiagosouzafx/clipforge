import { staticFile } from "remotion";

/**
 * src de um FontFace para uma fonte de public/fonts. Se o arquivo não existir (fonte comercial que não foi copiada
 * para este PC), o navegador cai na substituta do Google gravada em public/fonts/substituta/<mesmo caminho>.
 */
export function fontSrc(path: string): string {
  return `url('${staticFile(`fonts/${path}`)}'), url('${staticFile(`fonts/substituta/${path}`)}')`;
}
