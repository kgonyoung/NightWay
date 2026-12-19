$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$Source = Join-Path $Root "FINAL_REPORT.md"
$Target = Join-Path $Root "NightWay_최종보고서.docx"
$TempDir = Join-Path $Root ".docx_tmp"

function Escape-Xml([string]$Text) {
    return [System.Security.SecurityElement]::Escape($Text)
}

function Add-Paragraph([string]$Text, [string]$Style = "", [bool]$Bold = $false) {
    $styleXml = ""
    if ($Style -ne "") {
        $styleXml = "<w:pPr><w:pStyle w:val=`"$Style`"/></w:pPr>"
    }
    $boldXml = ""
    if ($Bold) {
        $boldXml = "<w:rPr><w:b/></w:rPr>"
    }
    return "<w:p>$styleXml<w:r>$boldXml<w:t xml:space=`"preserve`">$(Escape-Xml $Text)</w:t></w:r></w:p>"
}

function Add-Table([string[]]$Lines) {
    $rows = New-Object System.Collections.Generic.List[string]
    for ($i = 0; $i -lt $Lines.Count; $i++) {
        $line = $Lines[$i].Trim().Trim("|")
        $cells = $line -split "\|"
        $isSeparator = $true
        foreach ($cell in $cells) {
            if (($cell.Trim() -notmatch "^:?-{3,}:?$")) {
                $isSeparator = $false
            }
        }
        if ($isSeparator) { continue }

        $cellXml = New-Object System.Collections.Generic.List[string]
        foreach ($cell in $cells) {
            $cellText = $cell.Trim()
            $cellParagraph = Add-Paragraph $cellText "" ($i -eq 0)
            $cellXml.Add("<w:tc><w:tcPr><w:tcW w:w=`"2400`" w:type=`"dxa`"/></w:tcPr>$cellParagraph</w:tc>")
        }
        $rows.Add("<w:tr>$($cellXml -join '')</w:tr>")
    }
    return "<w:tbl><w:tblPr><w:tblStyle w:val=`"TableGrid`"/><w:tblW w:w=`"0`" w:type=`"auto`"/></w:tblPr>$($rows -join '')</w:tbl>"
}

if (Test-Path $TempDir) {
    Remove-Item -LiteralPath $TempDir -Recurse -Force
}
New-Item -ItemType Directory -Path $TempDir | Out-Null
New-Item -ItemType Directory -Path (Join-Path $TempDir "_rels") | Out-Null
New-Item -ItemType Directory -Path (Join-Path $TempDir "word") | Out-Null
New-Item -ItemType Directory -Path (Join-Path $TempDir "word/_rels") | Out-Null

$body = New-Object System.Collections.Generic.List[string]
$tableLines = New-Object System.Collections.Generic.List[string]

function Flush-Table {
    if ($script:tableLines.Count -gt 0) {
        $script:body.Add((Add-Table $script:tableLines.ToArray()))
        $script:tableLines.Clear()
    }
}

$lines = Get-Content -LiteralPath $Source -Encoding UTF8
foreach ($raw in $lines) {
    $line = $raw.TrimEnd()
    if ($line.StartsWith("|") -and $line.EndsWith("|")) {
        $tableLines.Add($line)
        continue
    }

    Flush-Table

    if ($line -eq "") {
        $body.Add((Add-Paragraph ""))
    } elseif ($line.StartsWith("# ")) {
        $body.Add((Add-Paragraph $line.Substring(2).Trim() "Title"))
    } elseif ($line.StartsWith("## ")) {
        $body.Add((Add-Paragraph $line.Substring(3).Trim() "Heading1"))
    } elseif ($line.StartsWith("### ")) {
        $body.Add((Add-Paragraph $line.Substring(4).Trim() "Heading2"))
    } elseif ($line.StartsWith("- ")) {
        $body.Add((Add-Paragraph ("• " + $line.Substring(2).Trim()) "ListParagraph"))
    } elseif ($line -match "^\d+\. ") {
        $body.Add((Add-Paragraph $line "ListParagraph"))
    } else {
        $body.Add((Add-Paragraph $line))
    }
}
Flush-Table

$documentXml = @"
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    $($body -join "`n")
    <w:sectPr>
      <w:pgSz w:w="11906" w:h="16838"/>
      <w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/>
    </w:sectPr>
  </w:body>
</w:document>
"@

$contentTypes = @"
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"@

$rels = @"
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"@

$documentRels = @"
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>
"@

$styles = @"
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
    <w:rPr><w:rFonts w:ascii="Malgun Gothic" w:hAnsi="Malgun Gothic" w:eastAsia="Malgun Gothic"/><w:sz w:val="21"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Title">
    <w:name w:val="Title"/><w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:after="240"/></w:pPr>
    <w:rPr><w:b/><w:rFonts w:ascii="Malgun Gothic" w:hAnsi="Malgun Gothic" w:eastAsia="Malgun Gothic"/><w:sz w:val="36"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="280" w:after="120"/></w:pPr>
    <w:rPr><w:b/><w:rFonts w:ascii="Malgun Gothic" w:hAnsi="Malgun Gothic" w:eastAsia="Malgun Gothic"/><w:sz w:val="28"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="180" w:after="80"/></w:pPr>
    <w:rPr><w:b/><w:rFonts w:ascii="Malgun Gothic" w:hAnsi="Malgun Gothic" w:eastAsia="Malgun Gothic"/><w:sz w:val="24"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="ListParagraph">
    <w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/>
    <w:pPr><w:ind w:left="360"/></w:pPr>
  </w:style>
  <w:style w:type="table" w:styleId="TableGrid">
    <w:name w:val="Table Grid"/>
    <w:tblPr><w:tblBorders>
      <w:top w:val="single" w:sz="4" w:space="0" w:color="999999"/>
      <w:left w:val="single" w:sz="4" w:space="0" w:color="999999"/>
      <w:bottom w:val="single" w:sz="4" w:space="0" w:color="999999"/>
      <w:right w:val="single" w:sz="4" w:space="0" w:color="999999"/>
      <w:insideH w:val="single" w:sz="4" w:space="0" w:color="999999"/>
      <w:insideV w:val="single" w:sz="4" w:space="0" w:color="999999"/>
    </w:tblBorders></w:tblPr>
  </w:style>
</w:styles>
"@

Set-Content -LiteralPath (Join-Path $TempDir "[Content_Types].xml") -Value $contentTypes -Encoding UTF8
Set-Content -LiteralPath (Join-Path $TempDir "_rels/.rels") -Value $rels -Encoding UTF8
Set-Content -LiteralPath (Join-Path $TempDir "word/_rels/document.xml.rels") -Value $documentRels -Encoding UTF8
Set-Content -LiteralPath (Join-Path $TempDir "word/document.xml") -Value $documentXml -Encoding UTF8
Set-Content -LiteralPath (Join-Path $TempDir "word/styles.xml") -Value $styles -Encoding UTF8

if (Test-Path $Target) {
    Remove-Item -LiteralPath $Target -Force
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($TempDir, $Target)
Remove-Item -LiteralPath $TempDir -Recurse -Force

Write-Output $Target
