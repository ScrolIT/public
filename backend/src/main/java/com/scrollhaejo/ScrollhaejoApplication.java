package com.scrollhaejo;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;

@SpringBootApplication
@ConfigurationPropertiesScan
public class ScrollhaejoApplication {

	public static void main(String[] args) {
		SpringApplication.run(ScrollhaejoApplication.class, args);
	}

}
