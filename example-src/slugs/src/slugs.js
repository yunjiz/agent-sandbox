import slugify from "slugify";

/** Turns a title into a URL slug, e.g. "Crème Brûlée!" -> "creme-brulee". */
export function toSlug(title) {
  return slugify(title);
}
