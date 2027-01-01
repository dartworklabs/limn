// The path this viewer is reached under (docs/handbook/viewer.md §바탕 경로). A front server that serves several papers
// from one origin gives each its own path (/p/<id>) and takes it off every request before the paper's server sees it: the
// server's addresses stay as they are, and the page adds the path to each one it asks for. The browser keeps one storage
// per origin, so what belongs to one paper is stored under a name that carries the path too.

/** '/p/<id>' as the server wrote it on <html> (limn.viewer.assemble at_base), with no slash at its end; '' for a viewer
 * at its origin's root. A module run without a page, as a rule's test is, has none. */
const BASE: string = typeof document === 'undefined' ? '' : document.documentElement.dataset.base || '';

/** The address the browser asks for a path of this paper's server ('/api/meta') at. */
function at(path: string): string {
  return BASE + path;
}

/** The name this paper's own value is stored under in the browser; a value every paper of the origin shares is stored
 * under its plain name. The path goes last, so a name keeps the prefix it is known by. */
function own(name: string): string {
  return name + BASE;
}

export { BASE, at, own };
