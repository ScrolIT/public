package com.scrollhaejo.common.web;

import java.util.List;

public record ItemsResponse<T>(List<T> items) {
}
