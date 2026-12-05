import { clsx, type ClassValue } from "clsx";

export function cn(...inputs: ClassValue[]) {
  return clsx(inputs);
}

/** Fora do lote: descartado pelo usuário ou rejeitado pela curadoria (assiste, mas não edita até trazer de volta). */
export const isOut = (status: string) => status === "descartado" || status === "rejeitado";
