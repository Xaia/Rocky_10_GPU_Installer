#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

APP_NAME=${APP_NAME:-rocky10-nvidia-installer}
RPM_VERSION=${RPM_VERSION:-1.0.0}
RPM_RELEASE=${RPM_RELEASE:-1}
TOPDIR=${TOPDIR:-"${SCRIPT_DIR}/rpmbuild"}
SPEC_FILE=${SPEC_FILE:-packaging/rocky10-nvidia-installer.spec}

if [ ! -x "${SCRIPT_DIR}/dist/${APP_NAME}" ]; then
    echo "Binary dist/${APP_NAME} not found. Run ./build.sh first." >&2
    exit 1
fi

if ! command -v rpmbuild >/dev/null 2>&1; then
    echo "Error: rpmbuild is not installed. Install rpm-build (sudo dnf install rpm-build)." >&2
    exit 2
fi

mkdir -p "${TOPDIR}/SOURCES" "${TOPDIR}/SPECS" "${TOPDIR}/BUILD" "${TOPDIR}/RPMS" "${TOPDIR}/SRPMS" "${TOPDIR}/BUILDROOT"

WORKDIR=$(mktemp -d)
trap 'rm -rf "${WORKDIR}"' EXIT

PAYLOAD_DIR="${WORKDIR}/${APP_NAME}-${RPM_VERSION}"
mkdir -p "${PAYLOAD_DIR}"
cp "dist/${APP_NAME}" "${PAYLOAD_DIR}/${APP_NAME}"
cp packaging/rocky10-nvidia-installer.desktop "${PAYLOAD_DIR}/rocky10-nvidia-installer.desktop"
cp README.md "${PAYLOAD_DIR}/README.md"

TARBALL="${TOPDIR}/SOURCES/${APP_NAME}-${RPM_VERSION}.tar.gz"
tar -C "${WORKDIR}" -czf "${TARBALL}" "${APP_NAME}-${RPM_VERSION}"

sed \
    -e "s/^Version:.*/Version:        ${RPM_VERSION}/" \
    -e "s/^Release:.*/Release:        ${RPM_RELEASE}%{?dist}/" \
    "${SPEC_FILE}" > "${TOPDIR}/SPECS/${APP_NAME}.spec"

rpmbuild --define "_topdir ${TOPDIR}" -bb "${TOPDIR}/SPECS/${APP_NAME}.spec"

find "${TOPDIR}/RPMS" -type f -name "*.rpm"
