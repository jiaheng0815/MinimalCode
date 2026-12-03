[CmdletBinding()]
param([switch]$Worker)

$ErrorActionPreference = "Stop"
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

function Write-Result {
    param([hashtable]$Value)
    $Value | ConvertTo-Json -Depth 10 -Compress
}

function Safe-Text {
    param(
        [object]$Value,
        [int]$Limit = 500
    )
    if ($null -eq $Value) {
        return ""
    }
    $text = [string]$Value
    $text = $text -replace "[\r\n\t]+", " "
    $text = $text.Trim()
    if ($text.Length -gt $Limit) {
        return $text.Substring(0, $Limit) + "..."
    }
    return $text
}

function Get-RuntimeKey {
    param([object]$Element)
    try {
        return (@($Element.GetRuntimeId()) -join ".")
    }
    catch {
        return ""
    }
}

function Get-Bounds {
    param([object]$Element)
    try {
        $bounds = $Element.Current.BoundingRectangle
        if ($bounds.IsEmpty) {
            return $null
        }
        return @{
            x = [int][Math]::Round($bounds.Left)
            y = [int][Math]::Round($bounds.Top)
            width = [int][Math]::Round($bounds.Width)
            height = [int][Math]::Round($bounds.Height)
        }
    }
    catch {
        return $null
    }
}

function Get-Patterns {
    param([object]$Element)
    $names = [System.Collections.Generic.List[string]]::new()
    $patterns = @(
        @("Value", [System.Windows.Automation.ValuePattern]::Pattern),
        @("Invoke", [System.Windows.Automation.InvokePattern]::Pattern),
        @("SelectionItem", [System.Windows.Automation.SelectionItemPattern]::Pattern),
        @("Toggle", [System.Windows.Automation.TogglePattern]::Pattern),
        @("ExpandCollapse", [System.Windows.Automation.ExpandCollapsePattern]::Pattern),
        @("ScrollItem", [System.Windows.Automation.ScrollItemPattern]::Pattern)
    )
    foreach ($entry in $patterns) {
        try {
            $object = $null
            if ($Element.TryGetCurrentPattern($entry[1], [ref]$object)) {
                $names.Add($entry[0])
            }
        }
        catch {
        }
    }
    return @($names)
}

function Add-Node {
    param(
        [object]$Element,
        [int]$Depth
    )
    if ($script:truncated) {
        return
    }
    if ($script:nodeCount -ge $script:maxNodes) {
        $script:truncated = $true
        return
    }
    $script:nodeCount += 1
    $index = $script:nodeCount
    $runtimeKey = Get-RuntimeKey $Element
    $runtimeId = @()
    if ($runtimeKey) {
        $runtimeId = @($runtimeKey.Split(".") | ForEach-Object { [int]$_ })
    }
    $name = ""
    $controlType = ""
    $automationId = ""
    $className = ""
    $enabled = $false
    $offscreen = $false
    $password = $false
    try {
        $name = Safe-Text $Element.Current.Name 500
        $controlType = ([string]$Element.Current.ControlType.ProgrammaticName) -replace "^ControlType\.", ""
        $automationId = Safe-Text $Element.Current.AutomationId 120
        $className = Safe-Text $Element.Current.ClassName 120
        $enabled = [bool]$Element.Current.IsEnabled
        $offscreen = [bool]$Element.Current.IsOffscreen
        $password = [bool]$Element.Current.IsPassword
    }
    catch {
    }
    if ($password) {
        $name = "[password field]"
    }
    $bounds = Get-Bounds $Element
    $patterns = @(Get-Patterns $Element)
    $record = [ordered]@{
        index = $index
        runtime_id = $runtimeId
        name = $name
        control_type = $controlType
        automation_id = $automationId
        class_name = $className
        enabled = $enabled
        offscreen = $offscreen
        password = $password
        bounds = $bounds
        patterns = $patterns
    }
    $script:elements.Add([pscustomobject]$record)
    if ($runtimeKey) {
        $script:byRuntime[$runtimeKey] = $Element
    }
    $indent = "  " * [Math]::Min($Depth, 30)
    $parts = [System.Collections.Generic.List[string]]::new()
    $parts.Add("$index")
    if ($controlType) {
        $parts.Add($controlType)
    }
    if ($name) {
        $parts.Add("`"$name`"")
    }
    if ($automationId) {
        $parts.Add("#$automationId")
    }
    if (-not $enabled) {
        $parts.Add("disabled")
    }
    if ($offscreen) {
        $parts.Add("offscreen")
    }
    if ($password) {
        $parts.Add("password")
    }
    $line = "$indent$($parts -join ' ')"
    $script:tree.Add($line)
    try {
        if ($Element.Current.HasKeyboardFocus) {
            $script:focusedTarget = $Element
            $script:focusedLabel = $line.Trim()
        }
    }
    catch {
    }
    if ($Depth -lt $script:maxDepth) {
        try {
            $child = [System.Windows.Automation.TreeWalker]::ControlViewWalker.GetFirstChild($Element)
            while ($null -ne $child -and -not $script:truncated) {
                Add-Node $child ($Depth + 1)
                $child = [System.Windows.Automation.TreeWalker]::ControlViewWalker.GetNextSibling($child)
            }
        }
        catch {
        }
    }
}

function Get-FocusedElement {
    return [string]$script:focusedLabel
}

function Get-SelectedText {
    try {
        $focused = $script:focusedTarget
        if ($null -eq $focused) {
            return ""
        }
        $pattern = $null
        if (-not $focused.TryGetCurrentPattern(
            [System.Windows.Automation.TextPattern]::Pattern,
            [ref]$pattern
        )) {
            return ""
        }
        $ranges = ([System.Windows.Automation.TextPattern]$pattern).GetSelection()
        return (($ranges | ForEach-Object { $_.GetText(4000) }) -join "`n").Trim()
    }
    catch {
        return ""
    }
}

function Find-ByRuntime {
    param([string]$RuntimeKey)
    if (-not $script:byRuntime.ContainsKey($RuntimeKey)) {
        throw "accessibility element is stale; observe the window again"
    }
    return $script:byRuntime[$RuntimeKey]
}

function Invoke-Request {
    param([object]$Request)
    try {
        if ($null -eq $Request -or $null -eq $Request.action) {
            throw "request must contain an action"
        }
        if ($Request.action -eq "ping") {
            return @{ ok = $true; worker = $true }
        }
        $hwnd = [IntPtr]([long]$Request.hwnd)
        if ($Request.action -eq "observe") {
            $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
            if ($null -eq $root) {
                throw "window does not expose UI Automation"
            }
            $script:maxDepth = [Math]::Max(1, [int]$Request.max_depth)
            $script:maxNodes = [Math]::Max(1, [int]$Request.max_nodes)
            $script:nodeCount = 0
            $script:truncated = $false
            $script:elements = [System.Collections.Generic.List[object]]::new()
            $script:tree = [System.Collections.Generic.List[string]]::new()
            $script:byRuntime = @{}
            $script:focusedTarget = $null
            $script:focusedLabel = ""
            Add-Node $root 0
            return @{
                ok = $true
                tree = ($script:tree -join "`n")
                focused_element = Get-FocusedElement
                selected_text = Get-SelectedText
                elements = @($script:elements)
                truncated = [bool]$script:truncated
            }
        }
        $runtimeId = @($Request.runtime_id)
        $runtimeKey = $runtimeId -join "."
        $target = Find-ByRuntime $runtimeKey
        if ($Request.action -eq "bounds") {
            return @{ ok = $true; bounds = (Get-Bounds $target) }
        }
        if ($Request.action -eq "set_value") {
            $pattern = $null
            if ($target.TryGetCurrentPattern(
                [System.Windows.Automation.ValuePattern]::Pattern,
                [ref]$pattern
            )) {
                ([System.Windows.Automation.ValuePattern]$pattern).SetValue(
                    [string]$Request.value
                )
                return @{ ok = $true; mode = "invoked" }
            }
            return @{
                ok = $true
                mode = "fallback"
                bounds = (Get-Bounds $target)
            }
        }
        if ([int]$Request.click_count -gt 1) {
            return @{
                ok = $true
                mode = "fallback"
                bounds = (Get-Bounds $target)
            }
        }
        $pattern = $null
        if ($target.TryGetCurrentPattern(
            [System.Windows.Automation.InvokePattern]::Pattern,
            [ref]$pattern
        )) {
            ([System.Windows.Automation.InvokePattern]$pattern).Invoke()
            return @{ ok = $true; mode = "invoked" }
        }
        if ($target.TryGetCurrentPattern(
            [System.Windows.Automation.SelectionItemPattern]::Pattern,
            [ref]$pattern
        )) {
            ([System.Windows.Automation.SelectionItemPattern]$pattern).Select()
            return @{ ok = $true; mode = "invoked" }
        }
        if ($target.TryGetCurrentPattern(
            [System.Windows.Automation.TogglePattern]::Pattern,
            [ref]$pattern
        )) {
            ([System.Windows.Automation.TogglePattern]$pattern).Toggle()
            return @{ ok = $true; mode = "invoked" }
        }
        return @{
            ok = $true
            mode = "fallback"
            bounds = (Get-Bounds $target)
        }
    }
    catch {
        return @{
            ok = $false
            error = Safe-Text $_.Exception.Message 1000
        }
    }
}

$script:byRuntime = @{}
if ($Worker) {
    while ($true) {
        $raw = [Console]::In.ReadLine()
        if ($null -eq $raw) {
            break
        }
        if (-not $raw.Trim()) {
            continue
        }
        try {
            $request = $raw | ConvertFrom-Json
            $result = Invoke-Request -Request $request
        }
        catch {
            $result = @{
                ok = $false
                error = Safe-Text $_.Exception.Message 1000
            }
        }
        Write-Result $result
        [Console]::Out.Flush()
    }
    exit 0
}

try {
    $raw = [Console]::In.ReadToEnd()
    $request = $raw | ConvertFrom-Json
    if ($null -eq $request -or $null -eq $request.action) {
        throw "request must contain an action"
    }
    $result = Invoke-Request -Request $request
    Write-Result $result
    if (-not $result.ok) {
        exit 1
    }
}
catch {
    Write-Result @{ ok = $false; error = Safe-Text $_.Exception.Message 1000 }
    exit 1
}
