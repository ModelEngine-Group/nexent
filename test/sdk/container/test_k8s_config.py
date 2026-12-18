# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for KubernetesContainerConfig"""

import pytest

from nexent.container.k8s_config import KubernetesContainerConfig


def test_default_configuration():
    config = KubernetesContainerConfig()
    assert config.namespace == "nexent"
    assert config.kubeconfig_path is None
    assert config.in_cluster is False
    assert config.service_port == 5020
    assert config.container_type == "kubernetes"
    config.validate()


def test_empty_namespace_is_invalid():
    with pytest.raises(ValueError, match="Kubernetes namespace is required"):
        KubernetesContainerConfig(namespace="").validate()
