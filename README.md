This projects is a collection of small helper scripts for working with FABulous.

# PathFinder

PathFinder is a simple router to find a route from one PIP to another in a FABulous pips.txt file.
It can be compiled for Linux or Windows.
Usage (Windows):
'.\\Pathfinder.exe \<PROJECT_DIRECTORY\> PATH' in powershell
Usage (Linux):
'./PathfinderLinux \<PROJECT_DIRECTORY\> PATH' in bash

Path example: 'X1Y1,LA_O,X1Y1,LH_I0'

# HeatMap

Prints absolut and relative heatmaps for BELs and PIPs of FABulous in the command line, for a given bitstream.

Usage:
'python3 heatmap.py \<fasm_file\> \<pips_file\>'
