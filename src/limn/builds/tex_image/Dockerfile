# The TeX tools `limn serve` runs LaTeX manuscripts with on a machine that has none (docs/handbook/build-sync.md).
# Limn builds this image on the first start that needs it and names it after this file's digest, so an edit here gives
# a new image. It holds tools only: no Limn code, no manuscript and no credentials.
FROM debian:trixie-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        latexmk texlive-latex-extra texlive-xetex texlive-luatex texlive-publishers texlive-science \
        texlive-bibtex-extra biber texlive-plain-generic texlive-fonts-recommended cm-super tex-gyre \
        texlive-lang-korean \
        fonts-noto-cjk fonts-nanum fontconfig ghostscript poppler-utils perl tzdata \
    && rm -rf /var/lib/apt/lists/*
