# The networks view took the product name

Status: corrected in source and covered by the product display name contract.
Installed presentation on Nitro and Predator remains pending.

## Symptom

With `tools/product.yml` set to Custosphera, the first workspace tab, the
networks view heading and the product glyph's map action said Custosphera.
Under the previous name they said Sfere only because the product and the
view had the same name. The window title of that tab was the product name
alone, while every other tab added its own name to it.

## Root cause

The seal view bound its tab label, its heading and the glyph's accessible
description to `shellState.productName`. While the product was called Sfere,
the shell read the product name and the view name as one word. The product
contract then refused any QML literal containing Sfere as a duplicate of the
shared name. That rule kept the binding in place, and the contract's shell
scenario opened every tab but the first.

The bare title had a second effect. The compositor adapter brings the
workspace forward by the prefix `Custosphera · `, which a title without a
second part never matches. A request to raise the open workspace on this tab
could not find its window.

## Fix

The view's own name is a QML literal: the tab reads Sfere, the heading reads
Sfere until a network is entered, and the glyph's action reads
"Open the Sfere map". The window title is `Custosphera · Sfere`, like the
other workspace titles, so the adapter's prefix now also matches it. The
product name still comes only from the shared input.

## Regression proof

`tests/product_display_name_contract.py` refuses the product name as a QML
literal and accepts Sfere only in the inventoried view strings, each exactly
once. Its shell scenario checks the tab label, the heading and the window
title of the view. It also checks that the idle desktop never says Sfere and
that the bar says it only as the map action.
`tests/host_quickshell_focus_navigation_contract.py` finds the tab by its
Sfere label. Binding the tab label back to the product name fails both.
