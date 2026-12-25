include ../../../scripts/component.mk

UPSTREAM_COMMIT := 84f2254257be5caa42cfe3cb29a6be09125c7f23
UPSTREAM_CHARTS := deployment/helm
CHARTS := k8s-hcu-plugin k8s-hcu-plugin-hami k8s-hcu-plugin-mig
CHART_VERSION := $(patsubst v%,%,$(VERSION))

CHART_METADATA := .version = strenv(CHART_VERSION) | \
	.annotations."dynamia.ai/redistribution-changes" = "Dynamia normalized the version for OCI packaging."
CHART_DEFAULTS := .[strenv(CHART_VALUES_KEY)].hcuDpCntr.image.repository = "ghcr.io/dynamia-ai/hygon/hcu-device-plugin" | \
	.[strenv(CHART_VALUES_KEY)].nodeSelector."kubernetes.io/arch" = "amd64" | .imagePullSecrets = [] | \
	(head_comment) as $$existing | . head_comment = ($$existing + "\nDynamia adapted the packaged defaults.")
CHECK_RENDER := select(.kind == "DaemonSet") | .spec.template.spec | \
	[(.nodeSelector."kubernetes.io/arch" == "amd64"), \
	(.containers[0].image == ("ghcr.io/dynamia-ai/hygon/hcu-device-plugin:" + strenv(IMAGE_TAG)))] | all
CHECK_HAMI_RBAC := select(.kind == "ClusterRole") | .rules | \
	[(map(select(.resources[] == "pods")) | .[0].verbs | contains(["delete"])), \
	(map(select(.resources[] == "configmaps")) | .[0].verbs | contains(["get", "create", "patch"]))] | all

.PHONY: app chart
app:
	bash ../../../scripts/import-image.sh \
		"https://github.com/HYGON-AI/k8s-hcu-device-plugin/releases/download/$(VERSION)/hcu-device-plugin-$(VERSION).tar" \
		33c9b84b35625443ec0d196943682fb72ce9ade4c0bcc161f630dda0e06a8865 \
		"$(OUT)/hcu-device-plugin" linux/amd64

chart:
	@set -euo pipefail; \
	tmp=$$(mktemp -d); \
	trap 'rm -rf "$$tmp"' EXIT; \
	curl --fail --silent --show-error --location --retry 3 \
		--output "$$tmp/source.tgz" "https://codeload.github.com/HYGON-AI/k8s-hcu-device-plugin/tar.gz/$(UPSTREAM_COMMIT)"; \
	tar -xzf "$$tmp/source.tgz" -C "$$tmp" --strip-components=1 \
		"k8s-hcu-device-plugin-$(UPSTREAM_COMMIT)/$(UPSTREAM_CHARTS)"; \
	patch -d "$$tmp/$(UPSTREAM_CHARTS)" -p1 < standalone.patch; \
	for name in $(CHARTS); do \
		chart="$$tmp/$(UPSTREAM_CHARTS)/$$name"; \
		UPSTREAM_VERSION="$(VERSION)" CHART_NAME="$$name" yq -e \
			'.name == strenv(CHART_NAME) and .appVersion == strenv(UPSTREAM_VERSION)' "$$chart/Chart.yaml" >/dev/null; \
		CHART_VERSION="$(CHART_VERSION)" yq -i '$(CHART_METADATA)' "$$chart/Chart.yaml"; \
		key=hcuDevicePlugin; \
		if [ "$$name" = k8s-hcu-plugin-mig ]; then key=hcuDevicePluginMig; fi; \
		CHART_VALUES_KEY="$$key" yq -i '$(CHART_DEFAULTS)' "$$chart/values.yaml"; \
		cp LICENSE "$$chart/"; \
		helm lint --strict "$$chart"; \
		helm template "$$name" "$$chart" > "$$tmp/rendered.yaml"; \
		IMAGE_TAG="$(VERSION)" yq eval-all -e '$(CHECK_RENDER)' "$$tmp/rendered.yaml" >/dev/null; \
		if [ "$$name" = k8s-hcu-plugin-hami ]; then \
			yq eval-all -e '$(CHECK_HAMI_RBAC)' "$$tmp/rendered.yaml" >/dev/null; \
		fi; \
		mkdir -p "$(OUT)/$$name"; \
		helm package "$$chart" --destination "$(OUT)/$$name"; \
	done
