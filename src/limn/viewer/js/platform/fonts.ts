// ------------------------------------------------ Web fonts that come in late
// The page's FontFaceSet and one way to hear that fonts have come in (onFontsIn), the same in every browser.

/** The page's FontFaceSet, held here for as long as the page. Safari's engine collects the object when no script holds
 * it, often while the page still starts, and the listeners on it go with it: no font that came after that was heard of. */
const PAGE_FONTS = document.fonts;

/** Call listener each time the web fonts that began to load are in: those on their way as the page starts, and later
 * ones, a slice of the interface font for letters not drawn before. Safari's engine says that fonts begin to load and
 * never that they are in - it sends no 'loadingdone' and no 'loadingerror' -, so what is waited for is
 * FontFaceSet.ready: a new promise each time loading begins, it resolves in every browser, also for a font not had. */
function onFontsIn(listener: () => void) {
  const callOnceIn = () => {
    void PAGE_FONTS.ready.then(listener);
  };
  PAGE_FONTS.addEventListener('loading', callOnceIn);
  callOnceIn();
}

export { PAGE_FONTS, onFontsIn };
