# The tools `limn serve` draws HWP and Word documents with (docs/handbook/build-sync.md): rhwp for .hwp and .hwpx,
# LibreOffice Writer for .docx, Poppler for the PDF. Limn builds this image once and names it after this file's digest,
# so an edit here gives a new image. It holds tools and fonts only: no Limn code, no document and no credentials.
FROM debian:trixie-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-writer-nogui poppler-utils perl fontconfig tzdata ca-certificates curl \
        fonts-noto-cjk fonts-nanum fonts-liberation2 fonts-crosextra-carlito fonts-crosextra-caladea \
    && rm -rf /var/lib/apt/lists/*
# rhwp (MIT, github.com/edwardkim/rhwp). A download that is not the one checked here stops the build.
RUN set -eu; \
    case "$(uname -m)" in \
        x86_64) sum=a926c0277572b40c977ec0721de09b45d11d2518c883bab652f7911418e41128 ;; \
        aarch64) sum=ce88b04194046daec4ba2cea05180baddd7451c38ed8631291a34a203fc5c330 ;; \
        *) echo "no rhwp for $(uname -m)" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o /tmp/rhwp.tar.gz \
        "https://github.com/edwardkim/rhwp/releases/download/v0.9.3/rhwp-v0.9.3-linux-$(uname -m).tar.gz"; \
    echo "$sum  /tmp/rhwp.tar.gz" | sha256sum -c -; \
    mkdir -p /opt; tar -xzf /tmp/rhwp.tar.gz -C /opt --no-same-owner; rm /tmp/rhwp.tar.gz; \
    ln -s /opt/rhwp/rhwp /usr/local/bin/rhwp; rhwp --version
# The fonts Korean documents name most, which may not be shipped, and the free ones that stand in for them.
RUN set -eu; \
    alias() { for name in $2; do printf '<alias binding="same"><family>%s</family><prefer><family>%s</family></prefer></alias>\n' \
        "$(echo "$name" | tr _ ' ')" "$1"; done; }; \
    { echo '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'; \
      alias 'NanumMyeongjo' '함초롬바탕 HCR_Batang 바탕 Batang 바탕체 BatangChe 궁서 Gungsuh 한컴바탕 신명조 명조 휴먼명조'; \
      alias 'NanumGothic' '함초롬돋움 HCR_Dotum 맑은_고딕 Malgun_Gothic 돋움 Dotum 돋움체 DotumChe 굴림 Gulim 굴림체 GulimChe 중고딕 HY중고딕 HY견고딕 HY헤드라인M'; \
      echo '</fontconfig>'; } > /etc/fonts/conf.d/45-limn-korean.conf; \
    fc-cache -f; fc-match 'Malgun Gothic' | grep -q Nanum
