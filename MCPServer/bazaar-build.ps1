<#
.SYNOPSIS
build.cmd's steps that require more than a batch file: finding the project's files and the Bazaar SDK, and checking the
package.

.DESCRIPTION
build.cmd runs "start" before building and "check" after building. The plugin template's build.cmd adds -Plugin to
both steps. "start" deletes from Packages any package that an earlier build made for the same mod version, and prints
the mod's name and the paths of the project files that build.cmd builds from. For a plugin, "start" also prints the
folder of the SDK made for the Bazaar version that the mod depends on: the folder given to build.cmd, otherwise the one
in that version's variable, such as BAZAAR_SDK_0_5, otherwise it will check the parent directory. "check" checks the
new package for mistakes that would keep Bazaar from loading the mod's plugin, deletes a package that has any such
mistakes, and prints a warning if any values reserved for the template plugin haven't been updated with your own
values.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)] [ValidateSet('start', 'check')] [string] $Step,
    [switch] $Plugin
)

$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
# Oldest first. Bazaar's tests check that the last entry is the mod ID of the Bazaar this SDK is for.
$bazaarVersions = [ordered]@{
    '0.5' = 'b829cadb-b570-46c5-a0ba-419434eb6398'
    '0.6' = 'f2719381-da26-4a86-8d2e-5fd533a77ba9'
}
$templateIds = @('63a9bd4c-c9fc-4d26-97c7-9a8a86e331be', 'f4d85239-ecea-43dc-b4ff-e64e23ad91b4')
# Split so the scaffold scripts, which put a new mod's names in place of the template's in every file, leave these.
$templateNames = @(('Template' + ' Plugin'), ('Template' + ' Lua Mod'))
$templateTeasers = @('A minimal plugin for the Bazaar Multi-DLL Mod Loader.', 'A minimal Lua mod for the Bazaar Multi-DLL Mod Loader.')
$latin1 = [Text.Encoding]::GetEncoding(28591)
# In bytes. Bazaar's tests check that it matches CIV_IMAGE_TEXT_LIMIT in host\CivHostImage.h.
$descriptionLimit = 65535
$tar = Join-Path $env:SystemRoot 'System32\tar.exe'

function Stop-Build([string] $message) {
    [Console]::Error.WriteLine("build: $message")
    exit 1
}

function Read-RawText([string] $path) {
    return $latin1.GetString([IO.File]::ReadAllBytes($path))
}

# Not run with &: in Windows PowerShell, a program's error output can become errors that stop this script.
function Invoke-Program([string] $file, [string] $arguments) {
    $start = New-Object Diagnostics.ProcessStartInfo $file, $arguments
    $start.UseShellExecute = $false
    $process = [Diagnostics.Process]::Start($start)
    $process.WaitForExit()
    return $process.ExitCode
}

# The document, or the parser's reason the file is not valid XML. Any other failure, such as a locked file, stops the
# script with its own message.
function Read-Xml([string] $path) {
    $xml = New-Object Xml.XmlDocument
    try {
        $xml.Load($path)
    } catch [Xml.XmlException] {
        return $_.Exception.GetBaseException().Message
    }
    return $xml
}

function Find-ProjectElement($xml, [string] $element) {
    return $xml.SelectSingleNode("/*[local-name()='Project']/*[local-name()='PropertyGroup']/*[local-name()='$element']")
}

function Read-SingleProjectFile([string] $folder, [string] $extension) {
    $files = @(Get-ChildItem -LiteralPath (Join-Path $root $folder) -Filter "*$extension" -File -ErrorAction SilentlyContinue)
    if ($files.Count -ne 1) {
        Stop-Build "Expected exactly one $extension file in the $folder folder, but found $($files.Count)."
    }
    $xml = Read-Xml $files[0].FullName
    if ($xml -is [string]) {
        Stop-Build "$folder\$($files[0].Name) is not valid XML, so build.cmd cannot read the file's settings. The XML reader's error: $xml Open the file in a text editor and fix the XML."
    }
    return @{ Path = "$folder\$($files[0].Name)"; Xml = $xml }
}

function Read-Project {
    $file = Read-SingleProjectFile 'mod' '.civ5proj'
    $xml = $file.Xml
    $name = ([string] (Find-ProjectElement $xml 'Name').InnerText).Trim()
    if (-not $name) {
        Stop-Build "No mod name was found in $($file.Path)."
    }
    $modVersion = Find-ProjectElement $xml 'ModVersion'
    if (-not $modVersion -or $modVersion.InnerText.Trim() -notmatch '^[1-9][0-9]{0,8}$') {
        Stop-Build "$($file.Path) has no <ModVersion> line with a whole number above 0."
    }
    $dependencies = $xml.SelectNodes("/*[local-name()='Project']/*[local-name()='PropertyGroup']/*[local-name()='ModDependencies']/*[local-name()='Association']/*[local-name()='Id']")
    return @{
        Path         = $file.Path
        Name         = $name
        Id           = ([string] (Find-ProjectElement $xml 'Guid').InnerText).Trim().ToLowerInvariant()
        Authors      = ([string] (Find-ProjectElement $xml 'Authors').InnerText).Trim()
        Teaser       = [string] (Find-ProjectElement $xml 'Teaser').InnerText
        Description  = [string] (Find-ProjectElement $xml 'Description').InnerText
        ModVersion   = [int] $modVersion.InnerText.Trim()
        Dependencies = @($dependencies | ForEach-Object { $_.InnerText.Trim().ToLowerInvariant() })
    }
}

function Read-PluginProject([string] $path) {
    $xml = Read-Xml (Join-Path $root $path)
    if ($xml -is [string]) {
        Stop-Build "$path is not valid XML, so build.cmd cannot read the file's settings. The XML reader's error: $xml Open the file in a text editor and fix the XML."
    }
    $release = $xml.SelectSingleNode("/VisualStudioProject/Configurations/Configuration[@Name='Release|Win32']")
    $output = if ($release) { $release.SelectSingleNode("Tool[@Name='VCLinkerTool']/@OutputFile") } else { $null }
    $value = if ($output) { $output.Value.Trim() } else { '' }
    if ($value -notmatch '^\$\(OutDir\)[\\/]([^\\/$]+\.dll)$') {
        Stop-Build ("$path does not give the file name of the DLL that the project's Release|Win32 configuration builds. " +
            'In Visual C++, set the linker''s Output File for Release|Win32 to $(OutDir)\ followed by the DLL''s file name, such as $(OutDir)\ScoreDoubler.dll.')
    }
    $dll = $Matches[1]
    $outDir = $release.GetAttribute('OutputDirectory').Trim()
    if ($outDir -notmatch '^\$\(ProjectDir\)[\\/]?out[\\/]?$') {
        Stop-Build ("$path does not set the Output Directory of the project's Release|Win32 configuration to src\out. " +
            'In Visual C++, set the General page''s Output Directory for Release|Win32 to $(ProjectDir)out, which is the folder src\out.')
    }
    $name = $xml.DocumentElement.GetAttribute('Name')
    $intermediate = $release.GetAttribute('IntermediateDirectory').Trim()
    # Visual C++ reads $(ProjectName) in any case.
    $byName = $intermediate -imatch [regex]::Escape('$(ProjectName)')
    $intermediate = $intermediate -ireplace [regex]::Escape('$(ProjectName)'), $name.Replace('$', '$$')
    return @{ Path = $path; Dll = $dll; Name = $name; ByName = $byName; Intermediate = $intermediate.TrimEnd('\', '/') }
}

function Read-PluginProjects {
    [string[]] $names = @(Get-ChildItem -LiteralPath (Join-Path $root 'src') -Filter '*.vcproj' -File -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
    if (-not $names.Count) {
        Stop-Build 'Found no .vcproj file in the src folder. Each plugin of the mod has its own Visual C++ project there.'
    }
    [Array]::Sort($names, [StringComparer]::OrdinalIgnoreCase)
    $dlls = New-Object 'System.Collections.Generic.Dictionary[string,string]' ([StringComparer]::OrdinalIgnoreCase)
    $intermediates = New-Object 'System.Collections.Generic.Dictionary[string,object]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($name in $names) {
        $project = Read-PluginProject "src\$name"
        if ($dlls.ContainsKey($project.Dll)) {
            Stop-Build "$($dlls[$project.Dll]) and $($project.Path) both build $($project.Dll). Give each project's DLL its own file name."
        }
        $other = if ($intermediates.ContainsKey($project.Intermediate)) { $intermediates[$project.Intermediate] } else { $null }
        if ($other -and $other.ByName -and $project.ByName) {
            Stop-Build "$($other.Path) and $($project.Path) are both named $($project.Name), so they keep their intermediate files in the same folder, and building one overwrites the other's. Give each project its own name, on the Name line of its .vcproj file."
        }
        if ($other) {
            Stop-Build ("$($other.Path) and $($project.Path) keep their intermediate files in the same folder, so building one overwrites the other's. " +
                'In Visual C++, set each project''s Intermediate Directory for Release|Win32 to $(ProjectDir)out\obj\$(ProjectName).')
        }
        $dlls[$project.Dll] = $project.Path
        $intermediates[$project.Intermediate] = $project
        $project
    }
}

function Get-BazaarVersion($project) {
    $found = @($bazaarVersions.Keys | Where-Object { $project.Dependencies -contains $bazaarVersions[$_] })
    if ($found.Count -gt 1) {
        Stop-Build "$($project.Path) depends on Bazaar $($found -join ' and '). A mod is built for a single Bazaar version. Keep the dependency on just one of those versions."
    }
    if (-not $found.Count) {
        $known = ($bazaarVersions.Keys | ForEach-Object { "Bazaar $_" }) -join ', '
        Stop-Build "$($project.Path) does not depend on a Bazaar version that this build script can build for ($known). Add a dependency on the mod ID of the Bazaar version that the mod runs on, from the table of mod IDs in the guide. To build for a newer Bazaar version, follow the steps in the guide's section `"A build for a new Bazaar version`"."
    }
    return $found[0]
}

function Test-SdkFolder([string] $folder) {
    return (Test-Path -LiteralPath (Join-Path $folder 'CivPlugin.vsprops') -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $folder 'include\CivPluginApi.h') -PathType Leaf)
}

# A header without CIV_HOST_API_RELEASE, such as Bazaar 0.5's, counts as its version's first release.
function Get-SdkApi([string] $folder) {
    $header = Read-RawText (Join-Path $folder 'include\CivPluginApi.h')
    $major = [regex]::Match($header, '#define CIV_HOST_API_MAJOR (\d+)')
    $minor = [regex]::Match($header, '#define CIV_HOST_API_MINOR (\d+)')
    if (-not $major.Success -or -not $minor.Success) {
        return $null
    }
    $release = [regex]::Match($header, '#define CIV_HOST_API_RELEASE (\d+)')
    $releaseNumber = if ($release.Success) { [int] $release.Groups[1].Value } else { 0 }
    return '{0}.{1}.{2}' -f [int] $major.Groups[1].Value, [int] $minor.Groups[1].Value, $releaseNumber
}

function Find-Sdk([string] $version) {
    $variable = 'BAZAAR_SDK_' + $version.Replace('.', '_')
    $named = [Environment]::GetEnvironmentVariable($variable)
    # build.cmd's argument. On a command line, a folder ending in \ or holding a ^ would not arrive intact.
    if ($env:BAZAAR_SDK_GIVEN) {
        $folder, $source = $env:BAZAAR_SDK_GIVEN, 'given to build.cmd'
    } elseif ($named) {
        $folder, $source = $named, "in $variable"
    } else {
        $folder = Split-Path $root
        if (-not (Test-SdkFolder $folder)) {
            $visualCpp = if ($env:BAZAAR_SDK) { " BAZAAR_SDK, which is set on this computer, is the variable that Visual C++ reads. build.cmd reads $variable." } else { '' }
            Stop-Build "No Bazaar SDK was found for Bazaar $version, which the mod depends on. Give build.cmd the SDK's folder, as in build.cmd `"C:\Bazaar $version SDK`", or set $variable to the SDK's folder.$visualCpp"
        }
        $source = 'above the project'
    }
    if (-not (Test-SdkFolder $folder)) {
        Stop-Build "The folder $source, '$folder', is not a Bazaar SDK: it has no CivPlugin.vsprops or include\CivPluginApi.h."
    }
    $api = Get-SdkApi $folder
    if (-not $api) {
        Stop-Build "The SDK's include\CivPluginApi.h, in '$folder', names no API version."
    }
    $sdkVersion = $api.Substring(0, $api.LastIndexOf('.'))
    if ($sdkVersion -ne $version) {
        Stop-Build "The SDK $source, '$folder', is for Bazaar $sdkVersion, but the mod depends on Bazaar $version. Build with Bazaar $version's SDK."
    }
    # Combining with '.' drops a separator at the end of the folder but keeps a drive root such as C:\ whole,
    # because C: alone means the current folder on drive C.
    return [IO.Path]::GetFullPath([IO.Path]::Combine($folder, '.'))
}

function Get-BuiltPackages([int] $modVersion) {
    Get-ChildItem -LiteralPath (Join-Path $root 'Packages') -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name.EndsWith(" (v $modVersion).civ5mod", [StringComparison]::OrdinalIgnoreCase) }
}

# The file positions of the exports that Bazaar reads, by name; a file that is not a 32-bit DLL throws. Offsets:
# Microsoft's PE format specification.
function Get-BazaarExports([byte[]] $data) {
    $peHeader = [BitConverter]::ToInt32($data, 0x3C)
    if ($peHeader -lt 0 -or [BitConverter]::ToUInt32($data, $peHeader) -ne 0x4550) {
        throw 'No PE header.'
    }
    $sectionCount = [BitConverter]::ToUInt16($data, $peHeader + 6)
    $optionalHeaderSize = [BitConverter]::ToUInt16($data, $peHeader + 20)
    $optionalHeader = $peHeader + 24
    if ([BitConverter]::ToUInt16($data, $optionalHeader) -ne 0x10B) {
        throw 'Not a 32-bit DLL.'
    }
    $sections = @(for ($i = 0; $i -lt $sectionCount; $i++) {
            $entry = $optionalHeader + $optionalHeaderSize + 40 * $i
            [pscustomobject]@{
                Size    = [Math]::Max([BitConverter]::ToUInt32($data, $entry + 8), [BitConverter]::ToUInt32($data, $entry + 16))
                Address = [long] [BitConverter]::ToUInt32($data, $entry + 12)
                Start   = [long] [BitConverter]::ToUInt32($data, $entry + 20)
            }
        })
    $toFilePosition = {
        param([long] $address)
        foreach ($section in $sections) {
            if ($address -ge $section.Address -and $address -lt $section.Address + $section.Size) {
                return $section.Start + $address - $section.Address
            }
        }
        throw "No section holds address $address."
    }
    $found = New-Object 'System.Collections.Generic.Dictionary[string,long]'
    $exportTableAddress = [BitConverter]::ToUInt32($data, $optionalHeader + 96)
    if ($exportTableAddress -eq 0) {
        return $found
    }
    $exportTable = & $toFilePosition $exportTableAddress
    $nameCount = [BitConverter]::ToUInt32($data, $exportTable + 24)
    # A DLL that exports only by ordinal may give 0 as the names' address, which no section holds.
    if ($nameCount -eq 0) {
        return $found
    }
    $functions = & $toFilePosition ([BitConverter]::ToUInt32($data, $exportTable + 28))
    $names = & $toFilePosition ([BitConverter]::ToUInt32($data, $exportTable + 32))
    $ordinals = & $toFilePosition ([BitConverter]::ToUInt32($data, $exportTable + 36))
    for ($i = 0; $i -lt $nameCount; $i++) {
        $nameStart = & $toFilePosition ([BitConverter]::ToUInt32($data, $names + 4 * $i))
        $nameEnd = [Array]::IndexOf($data, [byte] 0, [int] $nameStart)
        $name = [Text.Encoding]::ASCII.GetString($data, $nameStart, $nameEnd - $nameStart)
        if (@('CivPluginApiVersion', 'CivPluginApiRelease', 'CivPluginDescription') -cnotcontains $name) {
            continue
        }
        $ordinal = [BitConverter]::ToUInt16($data, $ordinals + 2 * $i)
        $found[$name] = & $toFilePosition ([BitConverter]::ToUInt32($data, $functions + 4 * $ordinal))
    }
    return $found
}

# $null means no CivPluginApiVersion. Its address holds two ints, the major and minor API version, and
# CivPluginApiRelease's one int (CivPluginApi.h). Bazaar counts a DLL without CivPluginApiRelease as built for its
# version's first release.
function Get-ExportedApi([byte[]] $data, $exports) {
    if (-not $exports.ContainsKey('CivPluginApiVersion')) {
        return $null
    }
    $at = $exports['CivPluginApiVersion']
    $release = if ($exports.ContainsKey('CivPluginApiRelease')) { [BitConverter]::ToInt32($data, $exports['CivPluginApiRelease']) } else { 0 }
    return '{0}.{1}.{2}' -f [BitConverter]::ToInt32($data, $at), [BitConverter]::ToInt32($data, $at + 4), $release
}

# $null means no CivPluginDescription, or one with no terminating zero.
function Get-ExportedDescription([byte[]] $data, $exports) {
    if (-not $exports.ContainsKey('CivPluginDescription')) {
        return $null
    }
    $start = [int] $exports['CivPluginDescription']
    $end = [Array]::IndexOf($data, [byte] 0, $start)
    if ($end -lt 0) {
        return $null
    }
    return $latin1.GetString($data, $start, $end - $start)
}

function Test-SettingName([string] $name) {
    return $name -cmatch '\A[A-Za-z0-9_]+\z'
}

# The number, or $null when Bazaar does not read text as one (CivParseInt in host\CivHostText.cpp).
function Get-WholeNumber([string] $text) {
    if ($text -cnotmatch '\A-?[0-9]{1,10}\z') {
        return $null
    }
    $value = [long] $text
    if ($value -lt [int]::MinValue -or $value -gt [int]::MaxValue) {
        return $null
    }
    return [int] $value
}

# What is wrong with a setting record, by the rules Bazaar reads it with, or $null.
function Get-SettingProblem([string[]] $fields) {
    $name = $fields[1]
    $kind = if ($fields.Count -gt 2) { $fields[2] } else { '' }
    if (-not (Test-SettingName $name)) {
        return 'gives a setting whose name is empty or holds a character other than a letter, a digit or an underscore'
    }
    if (@('on-off', 'number', 'choice') -cnotcontains $kind) {
        return "gives the setting $name a kind other than on-off, number or choice"
    }
    $count = if ($kind -ceq 'number') { 8 } else { 6 }
    if ($fields.Count -ne $count -or -not $fields[3]) {
        return "gives the setting $name with no label, or with a field missing or an extra field"
    }
    if ($kind -ceq 'on-off' -and @('true', 'false') -cnotcontains $fields[5]) {
        return "gives the on-or-off setting $name a starting value other than true or false"
    }
    if ($kind -ceq 'number') {
        $start = Get-WholeNumber $fields[5]
        $lowest = Get-WholeNumber $fields[6]
        $highest = Get-WholeNumber $fields[7]
        if ($null -eq $start -or $null -eq $lowest -or $null -eq $highest) {
            return "gives the number setting $name a value, lowest or highest that is not a whole number written in digits"
        }
        if ($start -lt $lowest -or $start -gt $highest) {
            return "gives the number setting $name a starting value outside its lowest and highest"
        }
    }
    return $null
}

# What is wrong with the choices and the conflicts that name a setting, once every setting is known, or $null.
function Get-SettingsFitProblem($settings, $starts, $choices, $conflicts) {
    $given = New-Object 'System.Collections.Generic.HashSet[string]'
    foreach ($choice in $choices) {
        $setting = $choice[1]
        $name = $choice[2]
        if (-not $settings.ContainsKey($setting) -or $settings[$setting] -cne 'choice') {
            return "gives the choice $name to $setting, which is not a choice setting it gives"
        }
        if (-not $given.Add("$setting`t$name")) {
            return "gives the setting $setting the choice $name twice"
        }
    }
    foreach ($setting in $settings.Keys) {
        if ($settings[$setting] -ceq 'choice' -and -not $given.Contains("$setting`t$($starts[$setting])")) {
            return "gives the choice setting $setting a starting choice that is not one of its choices"
        }
    }
    foreach ($setting in $conflicts) {
        if (-not $settings.ContainsKey($setting) -or $settings[$setting] -cne 'on-off') {
            return "names $setting in a conflict, which is not an on-or-off setting it gives"
        }
    }
    return $null
}

# What is wrong with a description's records, by the rules Bazaar reads them with (host\CivHostDescription.cpp), or $null.
function Get-DescriptionProblem([string] $text) {
    $seen = @{}
    $settings = New-Object 'System.Collections.Generic.Dictionary[string,string]'
    $starts = New-Object 'System.Collections.Generic.Dictionary[string,string]'
    $choices = New-Object 'System.Collections.Generic.List[string[]]'
    $conflicts = New-Object 'System.Collections.Generic.List[string]'
    foreach ($line in ($text -split "`n")) {
        if (-not $line) {
            continue
        }
        $fields = $line -split "`t"
        if ($fields.Count -lt 2) {
            return 'has a line with text but no tab'
        }
        if (@('depends', 'conflicts') -ccontains $fields[0]) {
            $most = if ($fields[0] -ceq 'conflicts') { 4 } else { 3 }
            if ($fields.Count -lt 3 -or $fields.Count -gt $most -or -not $fields[2] -or ($fields.Count -eq 4 -and -not $fields[3])) {
                return "gives a $($fields[0]) record that has no plugin ID, or that is missing a field or has an extra field"
            }
            if ($fields.Count -eq 4) {
                $conflicts.Add($fields[3])
            }
            continue
        }
        if ($fields[0] -ceq 'setting') {
            $problem = Get-SettingProblem $fields
            if ($problem) {
                return $problem
            }
            if ($settings.ContainsKey($fields[1])) {
                return "gives the setting $($fields[1]) twice"
            }
            $settings[$fields[1]] = $fields[2]
            $starts[$fields[1]] = $fields[5]
            continue
        }
        if ($fields[0] -ceq 'choice') {
            if ($fields.Count -ne 4 -or -not (Test-SettingName $fields[2]) -or -not $fields[3]) {
                return 'gives a choice record whose name is empty or holds a character other than a letter, a digit or an underscore, or that has no label, or a field missing or an extra field'
            }
            $choices.Add($fields)
            continue
        }
        if ($fields[0] -ceq 'event') {
            if ($fields.Count -ne 2 -or -not $fields[1]) {
                return 'gives an event record that has no name, or that holds an extra tab'
            }
            continue
        }
        if (@('id', 'name', 'version') -cnotcontains $fields[0]) {
            continue
        }
        if ($seen.ContainsKey($fields[0])) {
            return "gives its $($fields[0]) twice"
        }
        if ($fields.Count -ne 2 -or (-not $fields[1] -and $fields[0] -cne 'version')) {
            return "gives its $($fields[0]) empty or with an extra tab"
        }
        $seen[$fields[0]] = $true
    }
    foreach ($kind in @('id', 'name', 'version')) {
        if (-not $seen.ContainsKey($kind)) {
            return "gives no $kind"
        }
    }
    return Get-SettingsFitProblem $settings $starts $choices $conflicts
}

function Get-DescriptionId([string] $text) {
    foreach ($line in ($text -split "`n")) {
        if ($line.StartsWith("id`t", [StringComparison]::Ordinal)) {
            return $line.Substring(3)
        }
    }
}

# A path that Windows can't resolve, such as one with a character no file name may hold, stays as it is.
function Get-FullPathOrText([string] $path) {
    try {
        return [IO.Path]::GetFullPath($path)
    } catch {
        return $path
    }
}

function Get-UnpackedModProblems([string] $folder, [bool] $isPlugin, [string] $sdkApi, [string[]] $projectDlls) {
    $problems = New-Object 'System.Collections.Generic.List[string]'
    $modinfo = @(Get-ChildItem -LiteralPath $folder -Filter '*.modinfo' -File)
    if ($modinfo.Count -ne 1) {
        $problems.Add("it has $($modinfo.Count) mod descriptions (.modinfo files) instead of a single mod description")
        return $problems
    }
    $xml = Read-Xml $modinfo[0].FullName
    if ($xml -is [string]) {
        $problems.Add("its mod description is not valid XML. The XML reader's error: $xml")
        return $problems
    }
    $mod = $xml.SelectSingleNode('/Mod')
    if (-not $mod) {
        $problems.Add('its mod description has no <Mod> element, so it does not describe a mod')
        return $problems
    }
    $updates = @($mod.SelectNodes('Actions//UpdateDatabase') | ForEach-Object { $_.InnerText.Trim() })
    $affects = $mod.SelectSingleNode('Properties/AffectsSavedGames')
    $affectsSaves = $affects -and $affects.InnerText -eq '1'
    if ($updates.Count -and -not $affectsSaves) {
        $problems.Add('it changes the game''s database but is not set to affect saved games, so loading a save would leave those changes out. Set <AffectsSavedGames> to true in the .civ5proj')
    }
    foreach ($update in $updates) {
        $path = Join-Path $folder $update
        if ($update.EndsWith('.xml', [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $path -PathType Leaf)) {
            $rows = Read-Xml $path
            if ($rows -is [string]) {
                $problems.Add("the database update $update is not valid XML. The XML reader's error: $rows")
            }
        }
    }
    $prefix = (Get-Item -LiteralPath $folder).FullName.TrimEnd('\') + '\'
    # Resolved as Windows resolves them for Bazaar, so a leading .\ or a doubled backslash names the same file.
    $listed = @($mod.SelectNodes('Files/File') | ForEach-Object { Get-FullPathOrText (Join-Path $folder $_.InnerText.Trim().Replace('/', '\')) })
    [string[]] $dlls = @(Get-ChildItem -LiteralPath $folder -Recurse -File -Filter '*.dll' | ForEach-Object { $_.FullName.Substring($prefix.Length) })
    [Array]::Sort($dlls, [StringComparer]::OrdinalIgnoreCase)
    # Bazaar compares plugin IDs as UTF-8 text, ignoring case the same way on every computer.
    $ids = New-Object 'System.Collections.Generic.Dictionary[string,string]' ([StringComparer]::OrdinalIgnoreCase)
    $plugins = 0
    foreach ($dll in $dlls) {
        if (Add-DllProblems $folder $dll $listed $sdkApi $ids $problems) {
            $plugins++
        }
    }
    $packed = @($dlls | ForEach-Object { Split-Path $_ -Leaf })
    $lacking = 0
    foreach ($dll in $projectDlls) {
        if (-not ($packed | Where-Object { $_ -ieq $dll })) {
            $lacking++
            $problems.Add("it lacks $dll, which a project in src builds, so Bazaar would not find that plugin. Add a <Content> entry for $dll to the .civ5proj")
        }
    }
    if ($isPlugin -and -not $plugins -and -not $lacking) {
        $problems.Add('none of its DLLs stores the version of the plugin API, so Bazaar would not find the plugin. Add a CIV_PLUGIN_DESCRIPTION line to one of the plugin''s .cpp files')
    }
    if ($plugins -and -not $affectsSaves) {
        $problems.Add('it holds plugins but is not set to affect saved games, so Bazaar does not load them: a game loaded from a save would lack them. Set <AffectsSavedGames> to true in the .civ5proj')
    }
    return $problems
}

# $dll is the DLL's path inside the package. True when the DLL is a plugin, one that stores the version of the plugin API,
# as Bazaar tells plugins from other DLLs (host/CivHostMods.cpp).
function Add-DllProblems([string] $folder, [string] $dll, [string[]] $listed, [string] $sdkApi, $ids, $problems) {
    try {
        $bytes = [IO.File]::ReadAllBytes((Join-Path $folder $dll))
        $exports = Get-BazaarExports $bytes
        $api = Get-ExportedApi $bytes $exports
        $description = Get-ExportedDescription $bytes $exports
    } catch {
        $problems.Add("$dll could not be read as a 32-bit Windows DLL, the format that Civilization V requires")
        return $false
    }
    if (-not $api) {
        return $false
    }
    if ($listed -notcontains (Get-FullPathOrText (Join-Path $folder $dll))) {
        $problems.Add("its mod description does not list $dll among the mod's files, so Bazaar would not find the DLL. Keep the DLL's <Content> entry in the .civ5proj")
    }
    if ($sdkApi -and $api -ne $sdkApi) {
        $problems.Add("$dll declares API $api, but the SDK that it was built with is for $sdkApi")
    } elseif ($null -eq $description) {
        $problems.Add("$dll has no description. Add a CIV_PLUGIN_DESCRIPTION line to one of its .cpp files")
    } elseif ($description.Length -gt $descriptionLimit) {
        $problems.Add("the description in $dll is longer than the $descriptionLimit bytes that Bazaar reads")
    } elseif ($problem = Get-DescriptionProblem $description) {
        $problems.Add("the description in $dll $problem")
    } else {
        $id = [Text.Encoding]::UTF8.GetString($latin1.GetBytes((Get-DescriptionId $description)))
        if ($ids.ContainsKey($id)) {
            $problems.Add("$($ids[$id]) and $dll have the same plugin ID, `"$id`". Give each of the mod's plugins its own plugin ID")
        } else {
            $ids[$id] = $dll
        }
    }
    return $true
}

function Get-PackageProblems([string] $package, [bool] $isPlugin, [string] $sdkApi, [string[]] $projectDlls) {
    $unpacked = Join-Path ([IO.Path]::GetTempPath()) ('bazaar-build-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $unpacked | Out-Null
    try {
        if ((Invoke-Program $tar "-xf `"$package`" -C `"$unpacked`"") -ne 0) {
            return "Windows' tar could not unpack the package"
        }
        return (Get-UnpackedModProblems $unpacked $isPlugin $sdkApi $projectDlls)
    } finally {
        Remove-Item -LiteralPath $unpacked -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Get-TemplateLeftovers($project) {
    if ($templateIds -contains $project.Id) {
        "the .civ5proj still has the template's mod ID. Two mods with the same mod ID are treated as a single mod by the game, and Bazaar would mix their saved data. Put a new GUID on the <Guid> line (PowerShell's New-Guid makes one)"
    }
    if ($templateNames -contains $project.Name.Trim()) {
        "the mod is still called '$($project.Name)', the template's name. Change the .civ5proj's <Name> line"
    }
    if ($project.Authors -eq 'Your name') {
        "the .civ5proj's author is still 'Your name'. Change its <Authors> line"
    }
    foreach ($teaser in $templateTeasers) {
        if ($project.Teaser.Contains($teaser) -or $project.Description.Contains($teaser)) {
            "the .civ5proj's <Teaser> or <Description> still has the template's text '$teaser'. Describe your mod in those elements"
        }
    }
}

$project = Read-Project
if ($Step -eq 'start') {
    if (-not (Test-Path -LiteralPath $tar -PathType Leaf)) {
        Stop-Build "Windows' tar.exe, which checks the package, is not at $tar. tar.exe comes with Windows 10 version 1803 and later."
    }
    $found = [ordered]@{}
    if ($Plugin) {
        $found.SDK = Find-Sdk (Get-BazaarVersion $project)
        $pluginProjects = @(Read-PluginProjects)
        # Quoted, so that build.cmd's for loops keep a name with spaces whole.
        $found.VCPROJS = ($pluginProjects | ForEach-Object { "`"$($_.Path)`"" }) -join ' '
        $found.DLLS = ($pluginProjects | ForEach-Object { "`"$($_.Dll)`"" }) -join ' '
    }
    $found.NAME = $project.Name
    $found.PROJECT = $project.Path
    Get-BuiltPackages $project.ModVersion | Remove-Item -Force
    # build.cmd sets BUILD_<name> from each line, and takes a missing PROJECT line, printed last, for a failed start.
    foreach ($name in $found.Keys) {
        Write-Output "$name=$($found[$name])"
    }
    exit 0
}

$built = @(Get-BuiltPackages $project.ModVersion)
if ($built.Count -ne 1) {
    Stop-Build "The build made $($built.Count) packages ending in '(v $($project.ModVersion)).civ5mod' in Packages, not one."
}
# build.cmd sets BAZAAR_SDK to the SDK start found, and the plugin's .vcproj builds with that same variable.
$sdkApi = if ($Plugin) { Get-SdkApi $env:BAZAAR_SDK } else { $null }
$projectDlls = if ($Plugin) { @(Read-PluginProjects | ForEach-Object { $_.Dll }) } else { @() }
$problems = @(Get-PackageProblems $built[0].FullName $Plugin.IsPresent $sdkApi $projectDlls)
foreach ($leftover in Get-TemplateLeftovers $project) {
    Write-Output "build: warning: $leftover."
}
if ($problems.Count) {
    Remove-Item -LiteralPath $built[0].FullName -Force -ErrorAction SilentlyContinue
    $fate = if (Test-Path -LiteralPath $built[0].FullName) { 'Windows did not let build.cmd delete the package. Delete it yourself before you upload anything.' } else { 'build.cmd deleted the package, so that nobody can upload a broken package by mistake.' }
    Stop-Build ("Packages\$($built[0].Name) has these problems:`n" + (($problems | ForEach-Object { "  - $_" }) -join "`n") + "`n$fate")
}
Write-Output "build: checked Packages\$($built[0].Name)"
exit 0
