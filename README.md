This projects is a collection of small helper scripts for working with FABulous.

# PathFinder

PathFinder is a simple router to find a route from one PIP to another in a FABulous pips.txt file.
It can be compiled for Linux or Windows.

Usage (Windows):

'.\\Pathfinder.exe \<PROJECT\_DIRECTORY\> PATH' in powershell

Usage (Linux):

'./PathfinderLinux \<PROJECT\_DIRECTORY\> PATH' in bash

Path example: 'X1Y1,LA\_O,X1Y1,LH\_I0'

# HeatMap

Prints absolut and relative heatmaps for BELs and PIPs of FABulous in the command line, for a given bitstream.

Usage:

'python3 heatmap.py \<fasm\_file\> \<pips\_file\>'
