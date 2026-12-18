FROM nvcr.io/nvidia/doca/doca:devel-cuda13.0.0-3.5.0-devel-host

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        zsh curl git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# LaTeX-Toolchain für die Vorträge unter docs/talks (LuaLaTeX + biber + minted)
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        make latexmk biber \
        texlive-luatex \
        texlive-latex-recommended \
        texlive-latex-extra \
        texlive-fonts-recommended \
        texlive-fonts-extra \
        texlive-pictures \
        texlive-science \
        texlive-bibtex-extra \
        texlive-lang-german \
        texlive-plain-generic \
        python3-pygments \
    && rm -rf /var/lib/apt/lists/* \
    && luaotfload-tool --update

RUN sh -c "$(curl -fsSL https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/tools/install.sh)" "" --unattended

RUN chsh -s "$(command -v zsh)" root

RUN curl -LsSf https://astral.sh/uv/install.sh | sh
