all: slides.pdf

# latexmk -c räumt die Hilfsdateien nach dem Bauen wieder weg
slides.pdf: slides.tex slides.bib beamerthemeawesome.sty smile.sty
	latexmk -lualatex -interaction=nonstopmode -halt-on-error $<
	latexmk -c $<

clean:
	latexmk -C slides.tex

.PHONY: all clean
