import "server-only";
import { z } from "zod";

const backendSchema = z.object({
  BACKEND_API_URL: z.url({ protocol: /^https?$/ }).refine((value) => {
    let url: URL;
    try {
      url = new URL(value);
    } catch {
      return false;
    }
    return (
      !url.username &&
      !url.password &&
      url.pathname === "/" &&
      !url.search &&
      !url.hash
    );
  }),
  BACKEND_API_TOKEN: z.string().regex(/^[!-~]{16,}$/),
});

export function backendConfig() {
  return backendSchema.safeParse({
    BACKEND_API_URL: process.env.BACKEND_API_URL,
    BACKEND_API_TOKEN: process.env.BACKEND_API_TOKEN,
  });
}
