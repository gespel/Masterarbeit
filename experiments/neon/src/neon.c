#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include "big_model.h"
#include "big_model_neon.h"

void measure(int input_number, int number_of_runs) {
    for (int run_number = 0; run_number < number_of_runs; run_number++) {
        int16_t **input = malloc(sizeof(int16_t*) * input_number);

        for (int i = 0; i < input_number; i++) {
            input[i] = malloc(sizeof(int16_t) * 14);
            for (int j = 0; j < 14; j++) {
                input[i][j] = (rand() % 65536) - 32768;
            }
        }

        int16_t output[1] = {0};

        struct timespec start, end;
        long sum = 0;
        neural_network(input[0], output);
        clock_gettime(CLOCK_MONOTONIC, &start);
        for (int i = 0; i < input_number; i++) {
            neural_network(input[i], output);
            sum += output[0];
        }
        clock_gettime(CLOCK_MONOTONIC, &end);

        double ms = (end.tv_sec - start.tv_sec) * 1000.0 + (end.tv_nsec - start.tv_nsec) / 1e6;
        fprintf(stderr, "Summe: %ld\n", sum);
        fprintf(stderr, "Baseline-Laufzeit: %.3f ms\n", ms);
        printf("baseline,%d,%d,%f\n", run_number, input_number, ms);

        sum = 0;

        neon_neural_network(input[0], output);
        clock_gettime(CLOCK_MONOTONIC, &start);
        for (int i = 0; i < input_number; i++) {
            neon_neural_network(input[i], output);
            sum += output[0];
        }
        clock_gettime(CLOCK_MONOTONIC, &end);

        ms = (end.tv_sec - start.tv_sec) * 1000.0 + (end.tv_nsec - start.tv_nsec) / 1e6;
        fprintf(stderr, "Summe: %ld\n", sum);
        fprintf(stderr, "Neon-Laufzeit: %.3f ms\n", ms);
        printf("neon,%d,%d,%f\n", run_number, input_number, ms);

        for (int i = 0; i < input_number; i++) {
            free(input[i]);
        }
        free(input);
    }
}

int main() {
    srand((unsigned int)time(NULL));
    printf("variant,run_number,input_number,runtime_ms\n");

    for (int input_size = 2; input_size < 32768*4*4; input_size = input_size * 2) {
        measure(input_size, 30);
    }

    return 0;
}
