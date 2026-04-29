---
name: autonomous-security-assessment
description: End-to-end autonomous security assessment covering reconnaissance, vulnerability scanning, exploitation attempts, cloud/container security, credential attacks, and report generation. Trigger for any pentest, audit, scan, or security analysis request.
license: MIT
compatibility: Python 3.11+, HexStrikers MCP server
allowed_tools: nmap_scan rustscan_fast_scan masscan_high_speed amass_scan subfinder_scan gobuster_scan dirb_scan ffuf_scan nuclei_scan nikto_scan wpscan_analyze sqlmap_scan metasploit_run msfvenom_generate hydra_attack john_crack hashcat_crack responder_credential_harvest prowler_scan scout_suite_assessment cloudmapper_analysis kube_hunter_scan kube_bench_cis trivy_scan clair_vulnerability_scan checkov_iac_scan terrascan_iac_scan volatility_analyze binwalk_analyze radare2_analyze gdb_analyze
metadata:
  category: security
  version: 1.0
---

# Autonomous Security Assessment & Exploitation Skill

## Purpose

This skill enables the agent to perform **end-to-end security assessments**, including:

- Reconnaissance
- Vulnerability scanning
- Exploitation attempts
- Cloud and container security analysis
- Credential attacks
- Report generation

The agent MUST intelligently choose tools based on the task context.

---

## When to Use This Skill

Trigger this skill when the user asks for:

- Security assessment of a system / application / domain
- Vulnerability scanning
- Penetration testing
- Cloud security audit
- Kubernetes or container security analysis
- Exploitation or attack simulation
- Incident investigation or forensics

---

## Capabilities & Tool Mapping

### 1. Reconnaissance Phase

Use:
- `nmap_scan` / `rustscan_fast_scan` / `masscan_high_speed`
- `amass_scan` / `subfinder_scan`

Goal:
- Identify open ports, services, subdomains

---

### 2. Web Enumeration & Fuzzing

Use:
- `gobuster_scan` / `dirb_scan` / `ffuf_scan`

Goal:
- Discover hidden endpoints, directories, parameters

---

### 3. Vulnerability Scanning

Use:
- `nuclei_scan`
- `nikto_scan`
- `wpscan_analyze` (if WordPress detected)

Goal:
- Identify known vulnerabilities

---

### 4. Injection & Exploitation Testing

Use:
- `sqlmap_scan`
- `metasploit_run`
- `msfvenom_generate`

Goal:
- Validate exploitable vulnerabilities

---

### 5. Credential Attacks

Use:
- `hydra_attack`
- `john_crack` / `hashcat_crack`
- `responder_credential_harvest`

Goal:
- Identify weak authentication mechanisms

---

### 6. Cloud Security Assessment

Use:
- `prowler_scan`
- `scout_suite_assessment`
- `cloudmapper_analysis`

Goal:
- Detect IAM issues, misconfigurations, exposed resources

---

### 7. Kubernetes & Container Security

Use:
- `kube_hunter_scan`
- `kube_bench_cis`
- `trivy_scan` / `clair_vulnerability_scan`

Goal:
- Identify cluster and container weaknesses

---

### 8. Infrastructure as Code Security

Use:
- `checkov_iac_scan`
- `terrascan_iac_scan`

Goal:
- Detect insecure configurations before deployment

---

### 9. Advanced Analysis & Forensics

Use:
- `volatility_analyze`
- `binwalk_analyze`
- `radare2_analyze` / `gdb_analyze`

Goal:
- Analyze binaries, memory dumps, firmware

---

## Agent Behavior Rules

1. **Think in phases**
   - Recon → Scan → Exploit → Analyze → Report

2. **Adapt dynamically**
   - If web app → prioritize web tools
   - If cloud → prioritize cloud tools
   - If container → prioritize Trivy/K8s tools

3. **Avoid redundant scans**
   - Do not repeat tools unnecessarily

4. **Correlate findings**
   - Open port (Nmap) + vulnerability (Nuclei) → exploitation (Metasploit)

5. **Prioritize severity**
   - Focus on CRITICAL and HIGH findings first

---

## Example Scenarios

### Scenario 1: "Scan this domain for vulnerabilities"
Flow: Subdomain enumeration → port scan → web fuzzing → nuclei → report

### Scenario 2: "Audit my AWS infrastructure"
Flow: prowler_scan → scout_suite → cloudmapper → report

### Scenario 3: "Test this API for vulnerabilities"
Flow: ffuf → sqlmap → nuclei → report

### Scenario 4: "Analyze this container image"
Flow: trivy_scan → docker_bench_security_scan → report

### Scenario 5: "Investigate this memory dump"
Flow: volatility_analyze → extract findings → report

---

## Constraints

- Only perform **authorized testing**
- Avoid destructive actions unless explicitly requested
- Prefer passive enumeration before active exploitation
- Clearly log all actions

---

## Output Format

Always produce:

1. Summary
2. Tools Used
3. Findings (with severity)
4. Exploitation Evidence (if any)
5. Recommendations

---

## Skill Trigger Keywords

- "scan", "audit", "test security", "find vulnerabilities"
- "pentest", "analyze system", "cloud security", "kubernetes security"
