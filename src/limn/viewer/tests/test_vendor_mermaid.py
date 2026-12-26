"""The packaged, same-origin Mermaid module worker and its isolated response policy."""

from xml.etree import ElementTree

from helpers import PKG, Base, req, split_resp
from helpers_browser import BrowserBase

WORKER = "/vendor/mermaid/worker.mjs"
POLICY = "default-src 'none'; connect-src 'none'; frame-ancestors 'none'"
SVG = "{http://www.w3.org/2000/svg}"


class MermaidAsset(Base):
    """Only the dedicated module is served, through the usual read guards."""

    def test_module_and_refusals_have_their_own_policy(self):
        """Even an early refusal must keep the worker's network and origin restrictions."""
        for headers, expected in (
            ({}, 200),
            ({"Host": "other.example"}, 403),
            ({"Origin": "https://other.example"}, 403),
        ):
            status, response, body = split_resp(self.talk(req("GET", WORKER, headers=headers)))
            assert status == expected
            assert response["content-security-policy"] == POLICY
            assert response["cross-origin-resource-policy"] == "same-origin"
            assert response["x-content-type-options"] == "nosniff"
            if status == 200:
                assert response["content-type"] == "text/javascript; charset=utf-8"
                assert response["cache-control"] == "no-cache"
                assert body == (PKG / "vendor/mermaid/worker.mjs").read_bytes()

    def test_no_other_file_in_the_package_is_addressable(self):
        """Names of the notices, encoded paths and alternate scripts never select a file."""
        for leaf in ("LICENSE", "README.md", "other.mjs", "%77orker.mjs", "../pdfjs/pdf.min.mjs", "worker.mjs/"):
            assert split_resp(self.talk(req("GET", "/vendor/mermaid/" + leaf)))[0] == 404


class MermaidWorker(BrowserBase):
    """A module worker under the actual HTTP policy renders Korean text without a DOM or additional downloads."""

    def test_korean_labels_fit_their_boxes(self):
        """Measure the labels in Limn's bundled font against Mermaid's DOM-free layout, without mounting returned SVG."""
        page = self.browser.new_page()
        self.addCleanup(page.close)
        requests = []

        def serve(route):
            """Give the worker the handler's enforced headers and record every attempted resource load."""
            url = route.request.url
            if url == "http://viewer.test/":
                return route.fulfill(
                    content_type="text/html", body='<link rel="stylesheet" href="/vendor/pretendard/pretendard.css">'
                )
            if url.startswith("http://viewer.test/vendor/pretendard/"):
                return self.forward(route)
            requests.append(url)
            if url != "http://viewer.test" + WORKER:
                return route.abort()
            status, headers, body = self.talk(req("GET", WORKER))
            return route.fulfill(status=status, headers=headers, body=body)

        page.route("**/*", serve)
        page.goto("http://viewer.test/")
        label = "한글로 작성한 원고를 함께 검토합니다"
        for code in (
            f"flowchart LR\n A[{label}] --> B[완료]",
            f"sequenceDiagram\n participant A as {label}\n A->>B: 확인",
        ):
            reply = page.evaluate(
                """([path,code]) => new Promise((resolve,reject) => {
                    const worker = new Worker(path, {type:'module'});
                    const timer = setTimeout(() => {worker.terminate(); reject(Error('timeout'));}, 5000);
                    worker.onmessage = ({data}) => {if (data.ready) return; clearTimeout(timer); resolve(data);};
                    worker.onerror = e => {clearTimeout(timer); reject(Error(e.message));};
                    worker.postMessage({code});
                })""",
                [WORKER, code],
            )
            assert reply.keys() == {"svg"}, reply
            root = ElementTree.fromstring(reply["svg"])
            assert root.tag == SVG + "svg"
            assert root.find(".//" + SVG + "foreignObject") is None
            group = next(group for group in root.iter(SVG + "g") if group.find(SVG + "rect") is not None)
            lines = list(group.find(SVG + "text").itertext())
            assert " ".join(lines) == label
            width = page.evaluate(
                """async ([size,family,lines]) => {
                    const font = size + 'px ' + family;
                    if (!(await document.fonts.load(font,lines.join(' '))).length) throw Error('missing bundled font');
                    const ctx = document.createElement('canvas').getContext('2d');
                    ctx.font = font;
                    return Math.max(...lines.map(text => ctx.measureText(text).width));
                }""",
                [root.attrib["font-size"], root.attrib["font-family"], lines],
            )
            assert 0 < width < float(group.find(SVG + "rect").attrib["width"])
        assert requests == ["http://viewer.test" + WORKER] * 2


class MermaidFirefox(MermaidWorker):
    """Check the module worker and Korean text metrics in Firefox."""

    BROWSER_ENGINE = "firefox"


class MermaidWebKit(MermaidWorker):
    """Check the module worker and Korean text metrics in WebKit."""

    BROWSER_ENGINE = "webkit"
