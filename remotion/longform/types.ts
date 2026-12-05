import { z } from "zod";

export const LongformPropsSchema = z.object({
  videoSrc: z.string().default("cut.mp4"),
  width: z.number().default(1920),
  height: z.number().default(1080),
  fps: z.number().default(30),
  durationSec: z.number().default(15),
  editData: z.object({
    accent: z.string().optional(),
    broll: z.array(z.any()).optional(),
    lowerThirds: z.array(z.any()).optional(),
    chapters: z.array(z.any()).optional(),
    callouts: z.array(z.any()).optional(),
    soundtrack: z.object({
      enabled: z.boolean().optional(),
      file: z.string().optional(),
      volume: z.number().optional(),
    }).optional(),
  }).default({}),
});

export type LongformProps = z.infer<typeof LongformPropsSchema>;
