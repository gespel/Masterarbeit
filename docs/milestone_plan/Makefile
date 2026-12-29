all: milestone_plan.pdf

# latexmk -c räumt die Hilfsdateien nach dem Bauen wieder weg
milestone_plan.pdf: milestone_plan.tex
	latexmk -pdf -interaction=nonstopmode -halt-on-error $<
	latexmk -c $<

clean:
	latexmk -C milestone_plan.tex

.PHONY: all clean
