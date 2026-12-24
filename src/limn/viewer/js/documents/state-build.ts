interface ShownBuild {
  error: BuildStatus | null;
  cur: BuildStatus | null;
  unchanged: { pull: string } | null;
}
const SHOWN_BUILD: ShownBuild = {
  error: null,
  cur: null,
  unchanged: null,
};
function setBuildError(value: BuildStatus | null) {
  SHOWN_BUILD.error = value;
}
function setCurrentBuild(value: BuildStatus | null) {
  SHOWN_BUILD.cur = value;
}
function setBuildUnchanged(value: typeof SHOWN_BUILD.unchanged) {
  SHOWN_BUILD.unchanged = value;
}
// The source of the status line's word of another document's failed build (platform/notices.ts): one per document, gone
// once a build of it succeeds or it is on screen, where its panel and chip say it.
function buildFailureSource(doc: string | null) {
  return 'build ' + doc;
}
export { SHOWN_BUILD, buildFailureSource, setBuildError, setCurrentBuild, setBuildUnchanged };
