// A Vega loader that loads nothing: a chart in the workbench or in an email
// draws the rows it is given, so a spec's `data.url` (or a lookup's, or an
// image's) is refused rather than fetched. The workbench draws charts on its
// own origin, with the viewer's cookie, and the email renderer runs beside
// the server: neither should fetch what a spec names. A view's frame already
// may not reach any URL (views/host.ts). Links (`href`) still open on a click,
// and an image given as a `data:` URL still draws.

interface Sanitizer {
  sanitize(uri: string, options?: { context?: string }): Promise<unknown>;
}

export const REFUSED = "A chart here draws the rows it is given: it loads nothing from a URL";

const refuse = async (): Promise<never> => {
  throw new Error(REFUSED);
};

/** `base` (a `vega.loader()`) changed to refuse every load. */
export function inlineOnly<L extends Sanitizer>(base: L): L {
  const sanitize = base.sanitize.bind(base);
  return Object.assign(base, {
    sanitize: (uri: string, options?: { context?: string }) => {
      const context = options?.context;
      if (context === "href" || (context === "image" && typeof uri === "string" && /^data:/i.test(uri.trim()))) {
        return sanitize(uri, options);
      }
      return refuse();
    },
    http: refuse,
    file: refuse,
  });
}
