LATEX=lualatex -shell-escape
BIBTEX=biber

all: slides.pdf

slides.pdf: slides.tex
	$(LATEX) $<
	$(BIBTEX) $(basename $<)
	$(LATEX) $<
	$(LATEX) $<

clean:
	rm -f *.aux *.bbl *.blg *.log *.nav *.out *.snm *.toc *.bcf *.run.xml *.vrb *.synctex.gz slides.pdf *.fdb_latexmk *.fls *.bbl-SAVE-ERROR *.bcf-SAVE-ERROR
	rm -rf _minted-slides _minted
