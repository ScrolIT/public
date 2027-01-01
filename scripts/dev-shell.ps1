<#
dev 인스턴스에 SSM Session Manager 셸을 연다. Windows 팀원이 PowerShell 에서 실행한다.
dev-shell.sh 와 동작이 같다.

  .\scripts\dev-shell.ps1                          # 셸 열기
  .\scripts\dev-shell.ps1 -Setup operator-key.txt  # 최초 1회: 받은 키를 프로파일로 등록

키는 infra/dev/create-operator-access-key.sh 가 발급한 scrolit-dev-operator
유저의 것이다. 이 유저는 인스턴스 ID 조회와 세션 열기만 할 수 있고,
인스턴스를 켜고 끄는 건 wake-dev / hibernate-dev 워크플로가 한다.
Windows PowerShell 5.1 에서도 돌아야 한다.
#>
param(
  # create-operator-access-key.sh 의 출력(credentials 형식)을 담은 파일.
  [string]$Setup
)

# $PROFILE 은 PowerShell 의 자동 변수라 다른 이름을 쓴다.
$AwsProfile = if ($env:DEV_SHELL_PROFILE) { $env:DEV_SHELL_PROFILE } else { 'scrolit-dev' }
$Region = 'ap-northeast-2'
$InstanceIdParameter = '/scrolit/dev/instance-id'

function Fail([string]$Message) {
  [Console]::Error.WriteLine("error: $Message")
  exit 1
}

$aws = Get-Command aws -CommandType Application -ErrorAction SilentlyContinue
if (-not $aws) {
  Fail 'AWS CLI v2 is required. Install https://awscli.amazonaws.com/AWSCLIV2.msi and open a new PowerShell window.'
}

# 파일에서 두 값만 뽑아 프로파일로 등록한다.
if ($PSBoundParameters.ContainsKey('Setup')) {
  if (-not (Test-Path -LiteralPath $Setup -PathType Leaf)) {
    Fail "key file not found: $Setup"
  }

  $values = @{}
  foreach ($line in Get-Content -LiteralPath $Setup) {
    if ($line -match '^\s*(aws_access_key_id|aws_secret_access_key)\s*=\s*(\S+)\s*$') {
      $values[$Matches[1]] = $Matches[2]
    }
  }
  if (-not $values['aws_access_key_id'] -or -not $values['aws_secret_access_key']) {
    Fail 'aws_access_key_id and aws_secret_access_key not found in the key file.'
  }

  & $aws configure set aws_access_key_id $values['aws_access_key_id'] --profile $AwsProfile
  & $aws configure set aws_secret_access_key $values['aws_secret_access_key'] --profile $AwsProfile
  & $aws configure set region $Region --profile $AwsProfile

  # 키가 살아 있는지 바로 확인한다. sts 는 IAM 권한 없이도 호출된다.
  & $aws sts get-caller-identity --profile $AwsProfile --query Arn --output text | Out-Null
  if ($LASTEXITCODE -ne 0) {
    Fail "profile $AwsProfile was saved, but AWS rejected the key."
  }
  Write-Host "Saved profile $AwsProfile. Run .\scripts\dev-shell.ps1 to open a shell."
  exit 0
}

if (-not (Get-Command session-manager-plugin -CommandType Application -ErrorAction SilentlyContinue)) {
  Fail ('the Session Manager plugin is required. Install ' +
    'https://s3.amazonaws.com/session-manager-downloads/plugin/latest/windows/SessionManagerPluginSetup.exe ' +
    'and open a new PowerShell window.')
}

if (@(& $aws configure list-profiles) -notcontains $AwsProfile) {
  Fail "profile $AwsProfile not found. Register the key you received first: .\scripts\dev-shell.ps1 -Setup <key file>"
}

# 사용자 세션에 남지 않도록 환경 변수 대신 인자로 넘긴다.
$common = @('--profile', $AwsProfile, '--region', $Region)

# 인스턴스가 교체되면 ID 가 바뀌므로 매번 파라미터에서 읽는다.
$instanceId = & $aws ssm get-parameter --name $InstanceIdParameter `
  --query Parameter.Value --output text @common
if ($LASTEXITCODE -ne 0 -or -not $instanceId) {
  Fail "could not read $InstanceIdParameter. Check the key: aws sts get-caller-identity --profile $AwsProfile"
}

# stderr 를 파일로 받아 두었다가 실패 원인을 보고 안내한다. stdin/stdout 은
# 콘솔에 그대로 붙어 있어 세션 화면에는 영향이 없다.
$errFile = [System.IO.Path]::GetTempFileName()
Write-Host "Connecting to $instanceId as ssm-user (use sudo for docker)."
$proc = Start-Process -FilePath $aws.Path -NoNewWindow -Wait -PassThru `
  -RedirectStandardError $errFile `
  -ArgumentList (@('ssm', 'start-session', '--target', $instanceId) + $common)
$err = Get-Content -LiteralPath $errFile -Raw
Remove-Item -LiteralPath $errFile -ErrorAction SilentlyContinue

if ($err) {
  [Console]::Error.Write($err)
}

# 꺼져 있거나 막 켜져 SSM Agent 가 아직 붙지 않은 경우다. 이 유저에게는
# 인스턴스 상태를 볼 권한이 없어서 오류 코드로 판단한다.
if ($err -match 'TargetNotConnected') {
  Write-Host ''
  Write-Host 'The instance is stopped, or still starting. Wake it, wait a minute, and run this again:'
  Write-Host '  gh workflow run wake-dev.yml'
  Write-Host '  (or GitHub > Actions > Wake dev instance > Run workflow)'
}
exit $proc.ExitCode
