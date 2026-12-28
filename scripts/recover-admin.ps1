param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^https://')]
    [string]$ApiBase,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[^@\s]+@[^@\s]+\.[^@\s]+$')]
    [string]$Email,

    # Only for a lost phone with no recovery codes left.
    [switch]$ResetMfa
)

$ErrorActionPreference = 'Stop'
$tokenPointer = [IntPtr]::Zero
$passwordPointer = [IntPtr]::Zero
$confirmPointer = [IntPtr]::Zero
$token = $null
$password = $null
$confirmation = $null

try {
    if ($ResetMfa) {
        Write-Host "This also turns off two-step login for $Email. The new password alone will then sign in until it is set up again." -ForegroundColor Yellow
        if ((Read-Host 'Type RESET to continue') -cne 'RESET') {
            throw 'Cancelled. Nothing was changed.'
        }
    }

    $secureToken = Read-Host 'Temporary ADMIN_BOOTSTRAP_TOKEN' -AsSecureString
    $securePassword = Read-Host 'New administrator password' -AsSecureString
    $confirmPassword = Read-Host 'Confirm administrator password' -AsSecureString

    $tokenPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
    $passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
    $confirmPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($confirmPassword)
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($tokenPointer)
    $password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
    $confirmation = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($confirmPointer)

    if ($password -cne $confirmation) {
        throw 'The administrator passwords do not match.'
    }

    $payload = @{
        email = $Email
        password = $password
    }
    if ($ResetMfa) {
        $payload.reset_mfa = $true
    }
    $body = $payload | ConvertTo-Json

    $endpoint = "$($ApiBase.TrimEnd('/'))/api/v1/auth/recover-admin"
    $result = Invoke-RestMethod -Uri $endpoint -Method Post -ContentType 'application/json' `
        -Headers @{ 'X-Bootstrap-Token' = $token } -Body $body

    Write-Host "Recovered administrator account for $($result.email)." -ForegroundColor Green
    Write-Host 'All existing refresh sessions were revoked.' -ForegroundColor Green
    if ($ResetMfa) {
        if ($result.two_step_login_reset -eq $true) {
            Write-Host 'Two-step login was turned off. Set it up again after signing in.' -ForegroundColor Yellow
        }
        elseif ($result.two_step_login_reset -eq $false) {
            Write-Host 'Two-step login was not on, so there was nothing to turn off.' -ForegroundColor Yellow
        }
        else {
            Write-Host 'The API did not confirm the two-step login reset. Check that the current API version is deployed.' -ForegroundColor Red
        }
    }
    Write-Host 'Sign in, then remove ADMIN_BOOTSTRAP_TOKEN from Vercel and redeploy the API.' -ForegroundColor Yellow
}
finally {
    if ($tokenPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($tokenPointer)
    }
    if ($passwordPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
    }
    if ($confirmPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($confirmPointer)
    }
    $token = $null
    $password = $null
    $confirmation = $null
    $payload = $null
    $body = $null
}
