/** Long enough for the browser to have started reading the file. */
const RELEASE_AFTER_MS = 10_000;

/**
 * Hands a file to the browser to save. The page cannot tell whether the user kept it. The temporary
 * address exists only inside this page and is released shortly afterwards.
 */
export function saveFile(file: Blob, name: string): void {
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link); // Some browsers ignore a click on a link outside the page.
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), RELEASE_AFTER_MS);
}
