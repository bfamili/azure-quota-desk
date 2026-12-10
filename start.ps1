$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw 'Install Python 3.11 or newer, then run this script again.'
}
if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw 'Install Azure CLI from https://aka.ms/installazurecliwindows, then run az login.'
}
az extension show --name quota --only-show-errors 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    az extension add --name quota --only-show-errors
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the Azure quota extension.' }
}
az account show --only-show-errors 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    az login --output none
    if ($LASTEXITCODE -ne 0) { throw 'Azure sign-in did not complete.' }
}
python "$PSScriptRoot\app.py" @args
