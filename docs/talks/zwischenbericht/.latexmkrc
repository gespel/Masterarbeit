# LuaLaTeX mit shell-escape (für minted), biber für Literatur
$pdf_mode = 4;
$lualatex = 'lualatex -shell-escape -synctex=1 -interaction=nonstopmode -file-line-error %O %S';
$bibtex_use = 2;
