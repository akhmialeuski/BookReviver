// A page set line for line. The plugin gives the setting as JSON in the input `setting`, every length in points: the
// size of the page, the family of the typeface, the pictures with the files they are cut into, and the lines with
// their frames, sizes and alignments. With the input `measure`, the document sets nothing and gives instead the width
// of every line at the size `measure_size`, as metadata labelled `width`.
#let setting = json(bytes(sys.inputs.setting))
#set page(width: setting.width * 1pt, height: setting.height * 1pt, margin: 0pt)
// The edges of a line are the bounds of its ink, so a line is centred on the ink the page printed in its frame
#set text(font: setting.family, hyphenate: false, top-edge: "bounds", bottom-edge: "bounds")
#set par(spacing: 0pt, leading: 0pt)

#let placement = (left: left, centre: center)

#if "measure" in sys.inputs {
  for line in setting.lines {
    context [#metadata(measure(text(size: setting.measure_size * 1pt, line.text)).width.pt())<width>]
  }
} else {
  for picture in setting.pictures {
    place(
      top + left,
      dx: picture.left * 1pt,
      dy: picture.top * 1pt,
      image(picture.file, width: picture.width * 1pt, height: picture.height * 1pt),
    )
  }
  for line in setting.lines {
    // A justified line ends with a break that justifies it, since the last line of a paragraph is never justified
    let body = if line.align == "justify" {
      par(justify: true, line.text + linebreak(justify: true))
    } else {
      align(placement.at(line.align), line.text)
    }
    place(
      top + left,
      dx: line.left * 1pt,
      dy: line.top * 1pt,
      block(width: line.width * 1pt, height: line.height * 1pt, align(horizon, text(size: line.size * 1pt, body))),
    )
  }
}
