package com.orderdesk.config;

import com.orderdesk.model.Product;
import com.orderdesk.repository.ProductRepository;
import org.springframework.boot.CommandLineRunner;
import org.springframework.stereotype.Component;

/**
 * Seeds the same textile/garment catalog used in the Python prototype, so
 * both versions are directly comparable in a demo.
 */
@Component
public class CatalogSeeder implements CommandLineRunner {

    private final ProductRepository productRepository;

    public CatalogSeeder(ProductRepository productRepository) {
        this.productRepository = productRepository;
    }

    @Override
    public void run(String... args) {
        if (productRepository.count() > 0) return;

        productRepository.save(new Product("CTN-SHT-BLU-L", "Cotton Shirt Blue L", 450.0, 500));
        productRepository.save(new Product("CTN-SHT-WHT-M", "Cotton Shirt White M", 450.0, 500));
        productRepository.save(new Product("CTN-SHT-WHT-L", "Cotton Shirt White L", 450.0, 500));
        productRepository.save(new Product("DNM-JNS-BLK-32", "Denim Jeans Black 32", 850.0, 300));
        productRepository.save(new Product("DNM-JNS-BLU-34", "Denim Jeans Blue 34", 850.0, 300));
        productRepository.save(new Product("SLK-SAR-RED-FS", "Silk Saree Red Free Size", 2200.0, 100));
        productRepository.save(new Product("SLK-SAR-GRN-FS", "Silk Saree Green Free Size", 2200.0, 100));
        productRepository.save(new Product("PLY-TSH-GRY-XL", "Polyester T-Shirt Grey XL", 280.0, 600));
        productRepository.save(new Product("PLY-TSH-BLK-M", "Polyester T-Shirt Black M", 280.0, 600));
        productRepository.save(new Product("CTN-KUR-YLW-M", "Cotton Kurta Yellow M", 650.0, 250));
        productRepository.save(new Product("CTN-KUR-YLW-L", "Cotton Kurta Yellow L", 650.0, 250));
    }
}
