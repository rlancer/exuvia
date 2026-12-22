/**
 * A view's assets: its pictures, fonts, sounds and 3D models. The same list,
 * and the same limits, as `VIEW_ASSETS` in exuvia/project.py. Wherever a
 * view's files are text (the API, its saved versions, the frame), an asset is
 * its bytes as a base64 `data:` URL.
 */
const ASSETS: Record<string, string> = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".avif": "image/avif",
  ".gif": "image/gif",
  ".woff2": "font/woff2",
  ".mp3": "audio/mpeg",
  ".glb": "model/gltf-binary",
};

export const ASSET_MAX_BYTES = 5 * 1024 * 1024;

const suffix = (path: string) => path.slice(path.lastIndexOf("."));

const typeOf = (path: string): string | undefined => (Object.prototype.hasOwnProperty.call(ASSETS, suffix(path)) ? ASSETS[suffix(path)] : undefined);

export const isAsset = (path: string): boolean => typeOf(path) !== undefined;

/** Whether a browser draws it in an `<img>`. */
export const isPicture = (path: string): boolean => typeOf(path)?.startsWith("image/") ?? false;

/** What a file picker offers. */
export const ASSET_ACCEPT = Object.keys(ASSETS).join(",");

/** How many bytes a base64 data: URL holds. */
export function assetBytes(url: string): number {
  const body = url.slice(url.indexOf(",") + 1);
  return (body.length / 4) * 3 - (body.endsWith("==") ? 2 : body.endsWith("=") ? 1 : 0);
}

/** A dropped file's name as a view's file may be called: `IMG 1.JPG` is `IMG-1.jpg`. */
export function assetName(name: string): string {
  const ext = suffix(name).toLowerCase();
  const stem = name.slice(0, name.length - ext.length).replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^[^A-Za-z0-9_]+|-+$/g, "");
  return `${stem || "file"}${ext}`;
}

/** Why a file cannot be one of a view's assets, or null. */
export function assetProblem(file: { name: string; size: number }): string | null {
  if (!isAsset(assetName(file.name))) return `${file.name}: a view takes ${Object.keys(ASSETS).join(" ")}`;
  if (file.size > ASSET_MAX_BYTES)
    return `${file.name} is ${(file.size / (1024 * 1024)).toFixed(1)} MB: a view's picture, font, sound or model is at most ${ASSET_MAX_BYTES / (1024 * 1024)} MB`;
  return null;
}

/** A picked or dropped file as the data: URL a view's file is saved from. */
export async function readAsset(file: File): Promise<string> {
  const url = await new Promise<string>((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(new Error(`${file.name} could not be read`));
    r.readAsDataURL(file);
  });
  return `data:${typeOf(assetName(file.name))};base64,${url.slice(url.indexOf(",") + 1)}`;
}

/** How a view's code uses the asset at `path`, for its own folder's files. */
export function assetUse(path: string): string {
  if (path.endsWith(".woff2")) return `src: url("./${path}") in the view's CSS`;
  const name = path
    .slice(path.lastIndexOf("/") + 1, path.lastIndexOf("."))
    .replace(/[^A-Za-z0-9]+(.)?/g, (_m, c: string | undefined) => (c ?? "").toUpperCase());
  return `import ${/^[A-Za-z]/.test(name) ? name : `asset${name}`} from "./${path}"`;
}
